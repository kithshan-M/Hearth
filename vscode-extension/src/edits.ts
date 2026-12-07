// Shows proposed edits as diffs and applies the ones you approve.
import * as path from 'path';
import * as vscode from 'vscode';
import { Edit } from './api';

export const PROPOSAL_SCHEME = 'local-agent-proposal';

/** Serves the proposed (and, for new files, empty original) text to VS Code's diff editor. */
export class ProposalProvider implements vscode.TextDocumentContentProvider {
  private contents = new Map<string, string>();

  set(key: string, text: string): vscode.Uri {
    this.contents.set(key, text);
    return vscode.Uri.from({ scheme: PROPOSAL_SCHEME, path: '/' + key });
  }

  delete(key: string): void {
    this.contents.delete(key);
  }

  provideTextDocumentContent(uri: vscode.Uri): string {
    return this.contents.get(uri.path.slice(1)) ?? '';
  }
}

function normalize(text: string): string {
  return text.replace(/\r\n/g, '\n');
}

function isInside(child: string, parent: string): boolean {
  const rel = path.relative(parent, child);
  return !!rel && !rel.startsWith('..') && !path.isAbsolute(rel);
}

export async function showDiff(provider: ProposalProvider, id: string, edit: Edit): Promise<void> {
  const fileName = path.basename(edit.path);
  const right = provider.set(`${id}/${fileName}`, edit.proposed);
  let left: vscode.Uri;
  if (edit.original === null) {
    left = provider.set(`${id}/empty/${fileName}`, '');
  } else {
    left = vscode.Uri.file(edit.absolute_path);
  }
  const label = edit.original === null ? `${edit.path} (new file, proposed)` : `${edit.path} (current ↔ proposed)`;
  await vscode.commands.executeCommand('vscode.diff', left, right, label, { preview: true });
}

/**
 * Applies the edit through a WorkspaceEdit so it can be undone with Ctrl+Z, then saves the file.
 * Returns false if the user cancelled because the file changed since the agent read it.
 */
export async function applyEdit(edit: Edit, projectRoot: string): Promise<boolean> {
  const target = path.resolve(edit.absolute_path);
  if (!isInside(target, path.resolve(projectRoot))) {
    throw new Error(`Refused: ${edit.path} is outside the project folder.`);
  }
  const uri = vscode.Uri.file(target);
  const wsEdit = new vscode.WorkspaceEdit();

  let exists = true;
  try {
    await vscode.workspace.fs.stat(uri);
  } catch {
    exists = false;
  }

  if (exists) {
    const doc = await vscode.workspace.openTextDocument(uri);
    const current = normalize(doc.getText());
    if (edit.original === null || current !== normalize(edit.original)) {
      const choice = await vscode.window.showWarningMessage(
        `${edit.path} has changed since the agent read it. Applying will replace those changes.`,
        { modal: true }, 'Apply Anyway');
      if (choice !== 'Apply Anyway') {
        return false;
      }
    }
    const proposed = doc.eol === vscode.EndOfLine.CRLF
      ? normalize(edit.proposed).replace(/\n/g, '\r\n')
      : normalize(edit.proposed);
    const fullRange = new vscode.Range(doc.positionAt(0), doc.positionAt(doc.getText().length));
    wsEdit.replace(uri, fullRange, proposed);
  } else {
    wsEdit.createFile(uri, { ignoreIfExists: true });
    wsEdit.insert(uri, new vscode.Position(0, 0), edit.proposed);
  }

  if (!(await vscode.workspace.applyEdit(wsEdit))) {
    throw new Error(`VS Code could not apply the edit to ${edit.path}.`);
  }
  const doc = await vscode.workspace.openTextDocument(uri);
  await doc.save();
  await vscode.window.showTextDocument(doc, { preview: false });
  return true;
}
