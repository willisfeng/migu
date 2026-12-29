/**
 * SkylineWebcams 直播动态中转（Cloudflare Worker）
 *
 * 用途：SkylineWebcams 的 HLS 地址 hd-auth.skylinewebcams.com/live.m3u8?a=<token>
 * 中 token 由详情页动态下发且闲置约 1 分钟即失效，无法静态写进 m3u。
 * 本 Worker 在播放器请求时实时抓取对应摄像头详情页、提取最新 token 并 302 跳转，
 * 使 m3u 列表里只需保存固定的 Worker 地址即可长期有效。
 *
 * 回源：Cloudflare Worker 的出口 IP 会被 skylinewebcams 以 403 拒绝，
 * 因此先直连尝试，失败时自动走 apipost 公共代理回源（本项目 MIGU.py 同款）。
 * 已验证 token 不绑定出口 IP，分片免鉴权，故代理回源后 302 给播放器可正常播放。
 *
 * 部署：https://dash.cloudflare.com -> Workers & Pages -> Create Worker，
 * 将本文件内容粘贴后 Deploy，得到形如 https://skycam.<subdomain>.workers.dev 的地址，
 * 再把它设为环境变量 SKYLINE_WORKER 运行 skyline_live.py。
 *
 * m3u 条目格式：https://<worker>/?p=%2Fzh%2Fwebcam%2F...%2Fxxx.html
 */

const TOKEN_TTL_MS = 40000; // 实例内 token 缓存，避免每次 m3u8 刷新都回源抓详情页
const cache = new Map();
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
  + '(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36 Edg/150.0.0.0';

async function fetchDirect(detailUrl) {
  const resp = await fetch(detailUrl, {
    headers: {
      'User-Agent': UA,
      'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
      'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
      'Referer': 'https://www.skylinewebcams.com/zh.html',
    },
  });
  if (!resp.ok) throw new Error('direct ' + resp.status);
  return await resp.text();
}

async function fetchViaApipost(detailUrl) {
  const hp = [{ key: 'User-Agent', value: UA, is_checked: 1,
                field_type: 'string', not_None: 1, description: '' }];
  const body = {
    option: {
      scene: 'http_request', lang: 'zh-cn', globals: {},
      project: { request: { header: { parameter: hp }, query: { parameter: [] },
                body: { parameter: [] }, cookie: { parameter: [] },
                auth: { type: 'noauth' }, pre_tasks: [], post_tasks: [] } },
      collection: [{
        target_id: '3c5fd6a9786002', target_type: 'api', parent_id: '0',
        name: 'MIGU', method: 'GET', protocol: 'http/1.1', url: detailUrl,
        request: {
          header: { parameter: hp },
          query: { parameter: [], query_add_equal: 1 },
          body: { mode: 'None', parameter: [] },
          cookie: { parameter: [] }, restful: { parameter: [] },
          auth: { type: 'inherit' }, pre_tasks: [], post_tasks: [] },
        parents: [],
      }],
    },
    test_events: [{ type: 'api', data: { target_id: '3c5fd6a9786002',
      project_id: '57a21612a051000', parent_id: '0', target_type: 'api' } }],
  };
  const resp = await fetch('https://workspace.apipost.net/proxy/v2/http', {
    method: 'POST',
    headers: { 'content-type': 'application/json',
               'Referer': 'https://workspace.apipost.net/guest/apis' },
    body: JSON.stringify(body),
  });
  if (!resp.ok) throw new Error('apipost http ' + resp.status);
  const data = await resp.json();
  const r = data?.data?.data?.response;
  if (!r || r.status !== 'OK') throw new Error('apipost no response');
  return r.body || '';
}

export default {
  async fetch(request) {
    const url = new URL(request.url);
    const p = url.searchParams.get('p') || '';
    // 仅允许站内摄像头详情页路径，防止被用作任意 URL 代理
    if (!/^\/zh\/webcam\/[a-z0-9_\-\/]+\.html$/i.test(p) || p.includes('..')) {
      return new Response('Invalid camera path', { status: 400 });
    }

    const now = Date.now();
    const hit = cache.get(p);
    let target = hit && now - hit.t < TOKEN_TTL_MS ? hit.u : null;

    if (!target) {
      const detailUrl = 'https://www.skylinewebcams.com' + p;
      let html = '';
      try {
        html = await fetchDirect(detailUrl);
      } catch (e) {
        try {
          html = await fetchViaApipost(detailUrl);
        } catch (e2) {
          return new Response('Upstream failed: ' + e.message + ' / ' + e2.message, { status: 502 });
        }
      }
      const m = html.match(/source:\s*"(livee\.m3u8\?a=[^"]+)"/);
      if (!m) return new Response('Camera offline', { status: 404 });
      target = 'https://hd-auth.skylinewebcams.com/' + m[1].replace('livee.', 'live.');
      cache.set(p, { u: target, t: now });
    }

    return Response.redirect(target, 302);
  },
};
