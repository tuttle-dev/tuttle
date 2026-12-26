// Runs the script inside pr-template-check.yml. Run with: node --test .github/scripts/pr-template-check.test.js
const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');

const read = (...path) => readFileSync(join(__dirname, '..', ...path), 'utf8').replace(/\r\n/g, '\n');
const SCRIPT = read('workflows', 'pr-template-check.yml').split(/\n {10}script: \|\n/)[1].replace(/^ {12}/gm, '');
const TEMPLATE = read('PULL_REQUEST_TEMPLATE.md');
const TICKED = TEMPLATE.replaceAll('- [ ]', '- [x]');
const AsyncFunction = (async () => {}).constructor;

/** The message with which the check fails, or null if it passes. */
async function check(body, { permission = 'read', eventName = 'pull_request' } = {}) {
  let failure = null;
  const core = { info() {}, setFailed: (message) => { failure = message; } };
  const github = { rest: { repos: {
    getCollaboratorPermissionLevel: async () => ({ data: { permission } }),
    getContent: async () => ({ data: TEMPLATE }),
  } } };
  const context = { eventName, repo: { owner: 'o', repo: 'r' }, payload: { pull_request: { body, user: { login: 'sam' } } } };
  await new AsyncFunction('github', 'context', 'core', SCRIPT)(github, context, core);
  return failure;
}
const named = (message) => message.split('\n').filter((line) => line.startsWith('- [ ] '));

test('a checklist with every item ticked passes', async () => {
  assert.equal(await check(TICKED), null);
  assert.equal(await check(TICKED.replaceAll('[x]', '[X]').replaceAll('\n', '\r\n')), null);
});

test('every unticked item is named, also those with a condition', async () => {
  const items = TEMPLATE.split('\n').filter((line) => line.startsWith('- [ ] '));
  assert.ok(items.some((item) => item.includes('If my change')));
  assert.deepEqual(named(await check(TEMPLATE)), items);
  for (const item of items) assert.deepEqual(named(await check(TICKED.replace(item.replace('[ ]', '[x]'), item))), [item]);
});

test('a removed, reworded or annotated item is named', async () => {
  const item = '- [x] The test suite passes locally (`just test`).';
  for (const changed of ['', '- [x] The test suite passes in CI.', `${item} Not run.`]) {
    assert.deepEqual(named(await check(TICKED.replace(item, changed))), [item.replace('[x]', '[ ]')], changed);
  }
});

test('ticks in a comment do not count, and a missing checklist fails', async () => {
  const hidden = TICKED.replace(/<!--[\s\S]*?-->/g, '');
  assert.notEqual(await check(`${TEMPLATE}\n<!--\n${hidden}\n-->`), null);
  for (const body of ['Fixes #1', '', null]) assert.match(await check(body), /missing the "## Checklist" section/);
});

test('accounts with write access and the merge queue are not checked', async () => {
  assert.equal(await check(TEMPLATE, { permission: 'write' }), null);
  assert.equal(await check(TEMPLATE, { eventName: 'merge_group' }), null);
});
