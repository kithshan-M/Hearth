// The sidebar chat. The webview only displays things; all work happens here in the extension.
import * as vscode from 'vscode';
import * as api from './api';
import { applyEdit, ProposalProvider, showDiff } from './edits';

interface PendingEdit {
  edit: api.Edit;
  project: string;
}

export interface TaskContext {
  project: string;
  open_file?: string;
  selection?: string;
  diagnostics?: string[];
}

type ToWebview =
  | { type: 'user'; text: string }
  | { type: 'busy'; on: boolean }
  | { type: 'answer'; text: string; log: string[]; edits: { id: string; path: string; isNew: boolean }[] }
  | { type: 'error'; text: string }
  | { type: 'editStatus'; id: string; status: 'applied' | 'rejected' | 'pending'; note?: string }
  | { type: 'status'; text: string; ok: boolean }
  | { type: 'cleared' };

export class ChatViewProvider implements vscode.WebviewViewProvider {
  public static readonly viewId = 'localAgent.chat';

  private view?: vscode.WebviewView;
  private ready = false;
  private queue: ToWebview[] = [];
  private busy = false;
  private nextId = 1;
  private pending = new Map<string, PendingEdit>();
  private newConversation = false;

  constructor(
    private readonly extensionUri: vscode.Uri,
    private readonly proposals: ProposalProvider,
    private readonly collectContext: () => Promise<TaskContext>,
  ) {}

  resolveWebviewView(view: vscode.WebviewView): void {
    this.view = view;
    this.ready = false;
    view.webview.options = {
      enableScripts: true,
      localResourceRoots: [vscode.Uri.joinPath(this.extensionUri, 'media')],
    };
    view.webview.html = this.html(view.webview);
    view.webview.onDidReceiveMessage(msg => this.onMessage(msg));
    view.onDidDispose(() => {
      this.view = undefined;
      this.ready = false;
    });
  }

  // --- public API used by commands -------------------------------------------
  async sendTask(task: string, context?: TaskContext): Promise<void> {
    await this.reveal();
    if (this.busy) {
      vscode.window.showWarningMessage('The agent is still working on the previous task.');
      return;
    }
    let ctx: TaskContext;
    try {
      ctx = context ?? await this.collectContext();
    } catch (e) {
      this.post({ type: 'error', text: (e as Error).message });
      return;
    }

    this.post({ type: 'user', text: task });
    this.setBusy(true);
    const cfg = vscode.workspace.getConfiguration('localAgent');
    const timeoutMs = Math.max(1, cfg.get<number>('requestTimeoutMinutes', 30)) * 60_000;
    try {
      const result = await api.chat(this.serverUrl(), {
        ...ctx,
        task,
        new_conversation: this.newConversation,
      }, timeoutMs);
      this.newConversation = false;
      const edits = result.edits.map(edit => {
        const id = `e${this.nextId++}`;
        this.pending.set(id, { edit, project: ctx.project });
        return { id, path: edit.path, isNew: edit.original === null };
      });
      this.post({ type: 'answer', text: result.answer, log: result.log, edits });
      if (edits.length) {
        await this.openDiff(edits[0].id);
      }
    } catch (e) {
      this.post({ type: 'error', text: (e as Error).message });
    } finally {
      this.setBusy(false);
    }
  }

  async newChat(): Promise<void> {
    this.newConversation = true;
    for (const id of this.pending.keys()) {
      this.proposals.delete(id);
    }
    this.pending.clear();
    this.post({ type: 'cleared' });
    try {
      const ctx = await this.collectContext();
      await api.reset(this.serverUrl(), ctx.project);
      this.newConversation = false;
    } catch {
      // Server not running or no folder open: new_conversation is sent with the next task instead.
    }
  }

  async checkServer(): Promise<void> {
    try {
      const h = await api.health(this.serverUrl());
      if (h.model_runtime_reachable) {
        this.post({ type: 'status', ok: true, text: `Ready · ${h.model}` });
      } else {
        this.post({ type: 'status', ok: false,
          text: `Server is up, but the model runtime at ${h.llm_base_url} is not reachable. Start Ollama.` });
      }
    } catch (e) {
      this.post({ type: 'status', ok: false, text: (e as Error).message });
    }
  }

  // --- internals -------------------------------------------------------------
  private serverUrl(): string {
    return vscode.workspace.getConfiguration('localAgent').get<string>('serverUrl', 'http://127.0.0.1:5055');
  }

  private async reveal(): Promise<void> {
    if (!this.view) {
      await vscode.commands.executeCommand(`${ChatViewProvider.viewId}.focus`);
    } else {
      this.view.show(true);
    }
  }

  private setBusy(on: boolean): void {
    this.busy = on;
    this.post({ type: 'busy', on });
  }

  private post(msg: ToWebview): void {
    if (this.view && this.ready) {
      this.view.webview.postMessage(msg);
    } else {
      this.queue.push(msg);
    }
  }

  private async onMessage(msg: any): Promise<void> {
    switch (msg?.type) {
      case 'ready':
        this.ready = true;
        for (const m of this.queue.splice(0)) {
          this.view?.webview.postMessage(m);
        }
        this.view?.webview.postMessage({ type: 'busy', on: this.busy });
        await this.checkServer();
        break;
      case 'send':
        if (typeof msg.text === 'string' && msg.text.trim()) {
          await this.sendTask(msg.text.trim());
        }
        break;
      case 'new':
        await this.newChat();
        break;
      case 'diff':
        await this.openDiff(msg.id);
        break;
      case 'apply':
        await this.apply(msg.id);
        break;
      case 'reject':
        this.finish(msg.id, 'rejected');
        break;
    }
  }

  private async openDiff(id: string): Promise<void> {
    const p = this.pending.get(id);
    if (p) {
      await showDiff(this.proposals, id, p.edit);
    }
  }

  private async apply(id: string): Promise<void> {
    const p = this.pending.get(id);
    if (!p) {
      return;
    }
    try {
      if (await applyEdit(p.edit, p.project)) {
        this.finish(id, 'applied');
      } else {
        this.post({ type: 'editStatus', id, status: 'pending', note: 'Not applied.' });
      }
    } catch (e) {
      this.post({ type: 'editStatus', id, status: 'pending', note: (e as Error).message });
    }
  }

  private finish(id: string, status: 'applied' | 'rejected'): void {
    this.pending.delete(id);
    this.proposals.delete(id);
    this.post({ type: 'editStatus', id, status });
  }

  private html(webview: vscode.Webview): string {
    const media = (f: string) => webview.asWebviewUri(vscode.Uri.joinPath(this.extensionUri, 'media', f));
    const nonce = Array.from({ length: 32 }, () => Math.floor(Math.random() * 36).toString(36)).join('');
    return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${webview.cspSource}; script-src 'nonce-${nonce}';">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<link href="${media('chat.css')}" rel="stylesheet">
<title>Local Agent</title>
</head>
<body>
  <div id="status" class="status">Checking server…</div>
  <div id="messages" class="messages">
    <div class="hint">Ask the agent to fix a bug, explain code or add a feature.
    It sees your open file, selection and errors. Every change is shown as a diff for you to apply or reject.</div>
  </div>
  <form id="form" class="composer">
    <textarea id="input" rows="3" placeholder="Describe a task… (Enter to send, Shift+Enter for a new line)"></textarea>
    <div class="row">
      <span id="working" class="working" hidden>Working… <span id="elapsed">0s</span></span>
      <button type="submit" id="send">Send</button>
    </div>
  </form>
  <script nonce="${nonce}" src="${media('chat.js')}"></script>
</body>
</html>`;
  }
}
