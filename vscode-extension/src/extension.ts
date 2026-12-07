import * as path from 'path';
import * as vscode from 'vscode';
import { ChatViewProvider, TaskContext } from './chatView';
import { PROPOSAL_SCHEME, ProposalProvider } from './edits';

const MAX_SELECTION_CHARS = 8000;
const MAX_DIAGNOSTICS = 30;

/** The last real file editor: clicking in the chat or a diff must not lose the user's file. */
let lastFileEditor: vscode.TextEditor | undefined;

function currentFileEditor(): vscode.TextEditor | undefined {
  const active = vscode.window.activeTextEditor;
  if (active?.document.uri.scheme === 'file') {
    return active;
  }
  if (lastFileEditor && vscode.window.visibleTextEditors.includes(lastFileEditor)) {
    return lastFileEditor;
  }
  return vscode.window.visibleTextEditors.find(e => e.document.uri.scheme === 'file');
}

function formatDiagnostic(d: vscode.Diagnostic): string {
  const sev = d.severity === vscode.DiagnosticSeverity.Error ? 'error' : 'warning';
  const source = d.source ? ` (${d.source}${d.code ? ' ' + (typeof d.code === 'object' ? d.code.value : d.code) : ''})` : '';
  return `line ${d.range.start.line + 1}: ${sev}: ${d.message}${source}`;
}

/** Project folder, open file, selection and errors: what the agent needs to know about the editor. */
async function collectContext(options: { selection?: boolean } = {}): Promise<TaskContext> {
  const editor = currentFileEditor();
  const folder = editor
    ? vscode.workspace.getWorkspaceFolder(editor.document.uri) ?? vscode.workspace.workspaceFolders?.[0]
    : vscode.workspace.workspaceFolders?.[0];
  if (!folder || folder.uri.scheme !== 'file') {
    throw new Error('Open a project folder first (File → Open Folder). The agent only works inside it.');
  }
  const project = folder.uri.fsPath;
  const ctx: TaskContext = { project };
  if (!editor) {
    return ctx;
  }

  const doc = editor.document;
  const rel = path.relative(project, doc.uri.fsPath);
  if (rel.startsWith('..') || path.isAbsolute(rel)) {
    return ctx; // the open file is outside the project
  }
  ctx.open_file = rel.split(path.sep).join('/');

  const cfg = vscode.workspace.getConfiguration('localAgent');
  if (doc.isDirty && cfg.get<boolean>('saveFileBeforeSending', true)) {
    await doc.save();
  }
  if (options.selection !== false && !editor.selection.isEmpty) {
    const text = doc.getText(editor.selection);
    const start = editor.selection.start.line + 1;
    const end = editor.selection.end.line + 1;
    ctx.selection = `(lines ${start}-${end})\n` + (text.length > MAX_SELECTION_CHARS
      ? text.slice(0, MAX_SELECTION_CHARS) + '\n… [selection truncated]'
      : text);
  }
  const diags = vscode.languages.getDiagnostics(doc.uri)
    .filter(d => d.severity === vscode.DiagnosticSeverity.Error || d.severity === vscode.DiagnosticSeverity.Warning)
    .sort((a, b) => a.severity - b.severity || a.range.start.line - b.range.start.line)
    .slice(0, MAX_DIAGNOSTICS)
    .map(formatDiagnostic);
  if (diags.length) {
    ctx.diagnostics = diags;
  }
  return ctx;
}

export function activate(context: vscode.ExtensionContext): void {
  lastFileEditor = vscode.window.activeTextEditor?.document.uri.scheme === 'file'
    ? vscode.window.activeTextEditor : undefined;
  context.subscriptions.push(vscode.window.onDidChangeActiveTextEditor(e => {
    if (e?.document.uri.scheme === 'file') {
      lastFileEditor = e;
    }
  }));

  const proposals = new ProposalProvider();
  const chat = new ChatViewProvider(context.extensionUri, proposals, () => collectContext());

  context.subscriptions.push(
    vscode.workspace.registerTextDocumentContentProvider(PROPOSAL_SCHEME, proposals),
    vscode.window.registerWebviewViewProvider(ChatViewProvider.viewId, chat, {
      webviewOptions: { retainContextWhenHidden: true },
    }),

    vscode.commands.registerCommand('localAgent.fixErrors', async () => {
      let ctx: TaskContext;
      try {
        ctx = await collectContext({ selection: false });
      } catch (e) {
        vscode.window.showErrorMessage((e as Error).message);
        return;
      }
      if (!ctx.open_file) {
        vscode.window.showInformationMessage('Open a file from the project first.');
        return;
      }
      if (!ctx.diagnostics?.length) {
        vscode.window.showInformationMessage(`VS Code shows no errors or warnings in ${ctx.open_file}.`);
        return;
      }
      await chat.sendTask(`Fix the errors and warnings listed for ${ctx.open_file}. Read the file first, `
        + 'make the smallest correct changes, and explain each fix briefly.', ctx);
    }),

    vscode.commands.registerCommand('localAgent.askAboutSelection', async () => {
      let ctx: TaskContext;
      try {
        ctx = await collectContext();
      } catch (e) {
        vscode.window.showErrorMessage((e as Error).message);
        return;
      }
      if (!ctx.selection) {
        vscode.window.showInformationMessage('Select some code first.');
        return;
      }
      const question = await vscode.window.showInputBox({
        title: 'Ask about the selected code',
        prompt: 'What do you want to know or change?',
        value: 'Explain what this code does.',
      });
      if (question?.trim()) {
        await chat.sendTask(question.trim(), ctx);
      }
    }),

    vscode.commands.registerCommand('localAgent.newConversation', () => chat.newChat()),
    vscode.commands.registerCommand('localAgent.checkServer', () => chat.checkServer()),
  );
}

export function deactivate(): void {}
