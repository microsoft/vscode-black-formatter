import * as vscode from 'vscode';
import { editedRanges } from './editedRanges';

interface GitExtension {
    getAPI(version: 1): { getRepository(uri: vscode.Uri): { diffWithHEAD(path: string): Promise<string> } | null };
}

export function registerChangedLines(): vscode.Disposable {
    return vscode.commands.registerCommand('black-formatter.selectChangedLines', async () => {
        const editor = vscode.window.activeTextEditor;
        if (!editor || editor.document.languageId !== 'python') {
            return;
        }
        const { document } = editor;
        const { uri, version } = document;
        if (document.isDirty || uri.scheme !== 'file') {
            void vscode.window.showInformationMessage('Save the Python file before selecting changed lines.');
            return;
        }
        try {
            const git = await vscode.extensions.getExtension<GitExtension>('vscode.git')?.activate();
            const repository = git?.getAPI(1).getRepository(uri);
            if (!repository) {
                void vscode.window.showInformationMessage('Open a Python file in a Git repository.');
                return;
            }
            const patch = await repository.diffWithHEAD(uri.fsPath);
            if (editor !== vscode.window.activeTextEditor || version !== document.version) {
                return;
            }
            const selections = editedRanges(patch)
                .filter(({ last }) => last < document.lineCount)
                .map(
                    ({ first, last }) =>
                        new vscode.Selection(document.lineAt(first).range.start, document.lineAt(last).range.end),
                )
                .filter((selection) => !selection.isEmpty);
            if (!selections.length) {
                void vscode.window.showInformationMessage('No changed lines to select since HEAD.');
                return;
            }
            editor.selections = selections;
            editor.revealRange(selections[0]);
        } catch {
            void vscode.window.showWarningMessage('Could not compare the Python file with Git HEAD.');
        }
    });
}
