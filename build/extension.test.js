// Copyright (c) Microsoft Corporation. All rights reserved.
// Licensed under the MIT License.

const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');
const ts = require('typescript');

function load(deactivate = async () => {}) {
    const calls = [];
    const toolConfig = { isFormatter: true };
    const serverInfo = { name: 'Black', module: 'black' };
    const changedLinesCommand = { dispose() {} };
    const exports = {};
    const source = ts.transpileModule(readFileSync(path.join(__dirname, '..', 'src', 'extension.ts'), 'utf8'), {
        compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
    }).outputText;
    vm.runInNewContext(source, {
        exports,
        require(name) {
            switch (name) {
                case '../external/vscode-common-python-lsp/typescript/dist':
                    return {
                        loadServerDefaults(root) {
                            assert.equal(root, 'extension-root');
                            return serverInfo;
                        },
                        activateToolExtension(context, options) {
                            calls.push({ context, options });
                            return { deactivate };
                        },
                    };
                case './common/changedLines':
                    return { registerChangedLines: () => changedLinesCommand };
                case './common/constants':
                    return { EXTENSION_ROOT_DIR: 'extension-root', BLACK_TOOL_CONFIG: toolConfig };
                case './common/settings':
                    return {
                        logDefaultFormatter: () => calls.push('default formatter'),
                        logLegacySettings: () => calls.push('legacy settings'),
                    };
                default:
                    throw new Error(`Unexpected dependency: ${name}`);
            }
        },
    });
    return { extension: exports, calls, toolConfig, serverInfo, changedLinesCommand };
}

test('activation delegates common ownership while retaining Black identity and settings logging', async () => {
    const { extension, calls, toolConfig, serverInfo, changedLinesCommand } = load();
    const context = { subscriptions: [{ dispose() {} }] };
    await extension.activate(context);
    assert.equal(calls[0].context, context);
    assert.equal(calls[0].options.toolConfig, toolConfig);
    assert.deepEqual({ ...calls[0].options.serverInfo }, { name: 'Black Formatter', module: 'black' });
    assert.equal(serverInfo.name, 'Black');
    assert.deepEqual(calls.slice(1), ['default formatter', 'legacy settings']);
    assert.equal(context.subscriptions.length, 2);
    assert.equal(context.subscriptions[1], changedLinesCommand);
});

test('deactivation awaits the runtime and releases the handle once shutdown completes', async () => {
    let finish;
    let stops = 0;
    const stopping = new Promise((resolve) => {
        finish = resolve;
    });
    const { extension } = load(() => {
        stops++;
        return stopping;
    });
    await extension.deactivate();
    await extension.activate({ subscriptions: [] });
    let completed = false;
    const shutdown = extension.deactivate().then(() => {
        completed = true;
    });
    await Promise.resolve();
    assert.equal(stops, 1);
    assert.equal(completed, false);
    finish();
    await shutdown;
    assert.equal(completed, true);
    await extension.deactivate();
    assert.equal(stops, 1);
});

test('changed line selection groups edits without extending to the next context line', async () => {
    const source = ts.transpileModule(
        readFileSync(path.join(__dirname, '..', 'src', 'common', 'editedRanges.ts'), 'utf8'),
        {
            compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
        },
    ).outputText;
    const parser = await import('@mattbusel/throng-review/coordinates');
    const exports = {};
    vm.runInNewContext(source, { exports, require: () => parser });
    const ranges = exports.editedRanges('@@ -1,2 +1,3 @@\n-old\n+one\n+two\n keep\n@@ -8 +9 @@\n-old\n+three');
    assert.deepEqual(
        Array.from(ranges, ({ first, last }) => [first, last]),
        [
            [0, 1],
            [8, 8],
        ],
    );
    assert.equal(exports.editedRanges('@@ -1 +0,0 @@\n-old').length, 0);
});
