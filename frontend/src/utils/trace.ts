/** trace_id 生成工具：前端生成的请求级追踪标识（服务端未携带时会自行生成） */

const HEX = '0123456789abcdef';

/** 生成 32 位十六进制 trace_id */
export function newTraceId(): string {
  const buf = new Uint8Array(16);
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    crypto.getRandomValues(buf);
  } else {
    for (let i = 0; i < buf.length; i += 1) {
      buf[i] = Math.floor(Math.random() * 256);
    }
  }
  let out = '';
  for (let i = 0; i < buf.length; i += 1) {
    out += HEX[buf[i] >> 4];
    out += HEX[buf[i] & 0x0f];
  }
  return out;
}

/** 生成前端本地消息/组件标识 */
export function newLocalId(prefix = 'local'): string {
  const rand = Math.random().toString(36).slice(2, 10);
  return `${prefix}_${Date.now().toString(36)}_${rand}`;
}
