// Talks to the agent server. Uses Node's http module instead of fetch, because fetch gives up
// after 5 minutes without response headers and a CPU-only model can take longer than that.
import * as http from 'http';
import * as https from 'https';

export interface Edit {
  path: string;
  absolute_path: string;
  original: string | null; // null = new file
  proposed: string;
}

export interface ChatResult {
  answer: string;
  edits: Edit[];
  log: string[];
}

export interface ChatRequest {
  project: string;
  task: string;
  open_file?: string;
  selection?: string;
  diagnostics?: string[];
  new_conversation?: boolean;
}

export interface Health {
  status: string;
  model: string;
  llm_base_url: string;
  model_runtime_reachable: boolean;
}

export class ApiError extends Error {}

function request<T>(baseUrl: string, method: 'GET' | 'POST', path: string, body: unknown,
                    timeoutMs: number): Promise<T> {
  return new Promise((resolve, reject) => {
    let url: URL;
    try {
      url = new URL(path, baseUrl);
    } catch {
      reject(new ApiError(`Invalid server URL: ${baseUrl}`));
      return;
    }
    const lib = url.protocol === 'https:' ? https : http;
    const data = body === undefined ? undefined : Buffer.from(JSON.stringify(body), 'utf8');
    const req = lib.request(url, {
      method,
      headers: data ? { 'Content-Type': 'application/json', 'Content-Length': data.length } : {},
    }, res => {
      const chunks: Buffer[] = [];
      res.on('data', c => chunks.push(c));
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf8');
        let json: any;
        try {
          json = JSON.parse(text);
        } catch {
          reject(new ApiError(`Server returned ${res.statusCode}: ${text.slice(0, 300)}`));
          return;
        }
        if (res.statusCode !== 200) {
          const detail = typeof json?.detail === 'string' ? json.detail : JSON.stringify(json?.detail ?? json);
          reject(new ApiError(res.statusCode === 502 ? `Model call failed: ${detail}` : detail));
          return;
        }
        resolve(json as T);
      });
    });
    req.setTimeout(timeoutMs, () => req.destroy(new ApiError(`No answer after ${Math.round(timeoutMs / 60000)} minutes.`)));
    req.on('error', err => {
      const code = (err as NodeJS.ErrnoException).code;
      if (code === 'ECONNREFUSED') {
        reject(new ApiError(`The agent server is not running at ${baseUrl}. Start it with: cd agent-server, then python server.py`));
      } else {
        reject(err instanceof ApiError ? err : new ApiError(err.message));
      }
    });
    if (data) {
      req.write(data);
    }
    req.end();
  });
}

export function chat(baseUrl: string, body: ChatRequest, timeoutMs: number): Promise<ChatResult> {
  return request<ChatResult>(baseUrl, 'POST', '/chat', body, timeoutMs);
}

export function reset(baseUrl: string, project: string): Promise<unknown> {
  return request(baseUrl, 'POST', '/reset', { project }, 10_000);
}

export function health(baseUrl: string): Promise<Health> {
  return request<Health>(baseUrl, 'GET', '/health', undefined, 10_000);
}
