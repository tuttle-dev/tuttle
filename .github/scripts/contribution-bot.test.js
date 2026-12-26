// Run with: node --test .github/scripts/contribution-bot.test.js
const test = require('node:test');
const assert = require('node:assert/strict');
const { run, disclosure, isSafeToRun, todoItems, todoComment, deadline } = require('./contribution-bot.js');

const NOW = Date.parse('2026-06-30T07:00:00Z');
const ago = (days) => new Date(NOW - days * 24 * 60 * 60 * 1000).toISOString();
const LINE = 'Automated account: nightly agent, run by @sam, model: Some Model 1';

const check = (name, conclusion, step) => ({
  name, conclusion, url: 'https://github.com/x/runs/1',
  steps: { nodes: step ? [{ name: 'Set up', conclusion: 'SUCCESS' }, { name: step, conclusion: 'FAILURE' }] : [] },
});
const suite = (workflow, conclusion, checks = [], more = {}) => ({
  createdAt: ago(20), status: 'COMPLETED', conclusion,
  workflowRun: { event: 'pull_request', workflow: { name: workflow } }, checkRuns: { nodes: checks }, ...more,
});
const PASSED = [suite('Test', 'SUCCESS'), suite('PR Template Check', 'SUCCESS')];
const LINT = [suite('Test', 'FAILURE', [check('test (3.14)', 'FAILURE', 'Lint with ruff')]), PASSED[1]];

/** A pull request of an outside contributor, opened 20 days ago. */
function pullRequest({ suites = PASSED, reviews = [], labels = [], staleSince, status = 'SUCCESS', ...more } = {}) {
  return {
    number: 7, state: 'OPEN', isDraft: false, mergeable: 'MERGEABLE', body: 'Fixes #1', createdAt: ago(20), lastEditedAt: null,
    author: { login: 'sam', __typename: 'User' }, maintainers: new Set(['maintainer']), closingIssuesReferences: { totalCount: 1 },
    labels: { nodes: [...labels, ...(staleSince ? ['stale'] : [])].map((name) => ({ name })) },
    reviews: { nodes: reviews },
    timelineItems: { nodes: staleSince ? [{ createdAt: staleSince, label: { name: 'stale' } }] : [] },
    commits: { nodes: [{ commit: { committedDate: ago(20), status: { context: { state: status } }, checkSuites: { nodes: suites } } }] },
    ...more,
  };
}
const review = (state, days, login = 'maintainer') => ({ state, submittedAt: ago(days), author: { login, __typename: 'User' } });
const list = (days) => ({ id: 5, user: { login: 'github-actions[bot]' }, body: '<!-- pr-todo -->\n- [ ] x', updated_at: ago(days) });
const reply = (days) => ({ user: { login: 'sam' }, body: 'On it', created_at: ago(days) });

test('an automated account is recognized by its line', () => {
  assert.deepEqual(disclosure(`Fixes #1\r\n\r\n${LINE}\r\nMore`), { model: true });
  assert.deepEqual(disclosure('- **Automated account:** agent of @sam, **model:** X'), { model: true });
  assert.deepEqual(disclosure('Automated account: no-code agent of @sam'), { model: false });
});

test('mentioning the line is not a disclosure', () => {
  for (const body of [null, '', `<!--\n${LINE}\n-->`, `\`\`\`\n${LINE}\n\`\`\``, `> ${LINE}`, `Add \`${LINE}\``,
    'Automated account: <what it does>, model: <name>', 'Automated account:\nmodel: X', 'Automated account: no', 'Automated account: none, I am a person']) {
    assert.equal(disclosure(body), null, body);
  }
});

test('CI runs without a look only if CI, scripts, build files and dependencies are unchanged', () => {
  assert.ok(isSafeToRun([{ filename: 'tuttle/model.py' }, { filename: 'ui/src/App.tsx' }]));
  for (const filename of ['.github/workflows/x.yml', 'pyproject.toml', 'uv.lock', 'ui/package.json', 'ui/package-lock.json',
    'ui/.npmrc', 'ui/vite.config.ts', 'ui/tsconfig.json', 'tuttle-rpc.spec', 'justfile', 'scripts/smoke_core.py']) {
    assert.ok(!isSafeToRun([{ filename: 'tuttle/model.py' }, { filename }]), filename);
  }
  assert.ok(!isSafeToRun([{ filename: 'old.yml', previous_filename: '.github/workflows/x.yml' }]));
});

test('the to-do list names what is left', () => {
  const noTemplate = suite('PR Template Check', 'FAILURE', [check('check-template', 'FAILURE', 'Verify PR body')]);
  const count = (more) => todoItems(pullRequest(more), 'docs').length;
  assert.equal(count({}), 0);
  assert.match(todoItems(pullRequest({ suites: LINT }), 'docs')[0], /ruff format/);
  assert.equal(count({ suites: [LINT[0], noTemplate] }), 2);
  assert.equal(count({ suites: [suite('Test', 'TIMED_OUT', [check('test (3.14)', 'TIMED_OUT')])] }), 1);
  assert.equal(count({ suites: [noTemplate, { ...PASSED[1], createdAt: ago(1) }, PASSED[0]] }), 0, 'only the latest run counts');
  assert.equal(count({ suites: [], mergeable: 'CONFLICTING' }), 1);
  assert.equal(count({ mergeable: 'UNKNOWN', status: 'FAILURE' }), 1);
  assert.equal(count({ body: 'Automated account: agent of @sam' }), 1, 'the model is missing');
});

test('there is no to-do list before the checks have finished', () => {
  for (const suites of [[], [PASSED[1]], [...LINT, suite('Core Smoke Test', null, [], { status: 'IN_PROGRESS' })],
    [suite('Test', 'ACTION_REQUIRED'), LINT[1]]]) assert.equal(todoItems(pullRequest({ suites }), 'docs'), null);
});

test('a pull request needs an issue', () => {
  const asks = (body) => todoItems(pullRequest({ body, closingIssuesReferences: { totalCount: 0 } }), 'docs').length === 1;
  assert.ok(asks('No issue') && asks(null) && asks('<!-- Fixes #123 -->') && asks('See #12'));
  assert.ok(!asks('Part of #12') && !asks('Fixes #12') && !asks('Closes https://github.com/tuttle-dev/tuttle/issues/12'));
});

test('names chosen by the author of a pull request are never copied', () => {
  const evil = suite('Evil', 'FAILURE', [check('@everyone [x](http://evil)', 'FAILURE', 'constructor')]);
  const pr = pullRequest({ suites: [evil, PASSED[0]] });
  assert.doesNotMatch(todoComment(pr, todoItems(pr, 'docs')), /evil|everyone|function/i);
});

test('the to-do list states the time to respond', () => {
  assert.match(todoComment(pullRequest(), ['x']), /within 1 week/);
  assert.match(todoComment(pullRequest({ body: LINE }), ['x']), /within 2 days/);
  assert.doesNotMatch(todoComment(pullRequest({ author: { login: 'maintainer' } }), ['x']), /within/);
});

test('contributors have 1 week and 1 more, automated accounts 2 days and 2 more', () => {
  for (const [labels, days] of [[[], 7], [['automated'], 2]]) {
    const step = (more, since) => deadline(pullRequest({ labels, suites: LINT, ...more }), [list(since)], NOW);
    assert.equal(step({}, days - 1), null);
    assert.equal(step({}, days), 'stale');
    assert.equal(step({ staleSince: ago(days - 1) }, 19), null);
    assert.equal(step({ staleSince: ago(days) }, 19), 'close');
  }
});

test('a review starts the time, and an answer or an approval ends it', () => {
  const step = (reviews, comments = [], more = {}) => deadline(pullRequest({ reviews, ...more }), comments, NOW);
  assert.equal(step([review('CHANGES_REQUESTED', 8)]), 'stale');
  assert.equal(step([review('COMMENTED', 8)]), 'stale');
  assert.equal(step([review('CHANGES_REQUESTED', 6)]), null);
  assert.equal(step([review('CHANGES_REQUESTED', 9), review('APPROVED', 8)]), null);
  assert.equal(step([review('COMMENTED', 8, 'stranger')]), null);
  assert.equal(step([review('CHANGES_REQUESTED', 19)], [reply(8)]), null, 'now it is the turn of the reviewer');
  assert.equal(step([review('CHANGES_REQUESTED', 19)], [reply(1)], { staleSince: ago(8) }), 'clear');
  assert.equal(step([review('CHANGES_REQUESTED', 19), review('COMMENTED', 1)], [], { staleSince: ago(8) }), 'clear');
});

test('a push starts the time again, and waiting for approval is not the fault of the author', () => {
  const pushed = LINT.map((s) => ({ ...s, createdAt: ago(1) }));
  assert.equal(deadline(pullRequest({ suites: pushed }), [list(19)], NOW), null);
  assert.equal(deadline(pullRequest({ suites: pushed, staleSince: ago(8) }), [list(19)], NOW), 'clear');
  assert.equal(deadline(pullRequest({ suites: [suite('Test', 'ACTION_REQUIRED')] }), [list(19)], NOW), null);
  assert.equal(deadline(pullRequest({ staleSince: ago(8) }), [], NOW), 'clear', 'nothing is left to do');
  assert.equal(deadline(pullRequest({ suites: LINT }), [], NOW), null, 'the author was never told');
});

/** Run the bot against made-up data and return what it writes. */
async function runBot({ payload = {}, prs = [], issues = [], comments = [], waiting = [], files = [{ filename: 'tuttle/a.py' }], headNow }) {
  const writes = [];
  const write = (name) => async (args) => void writes.push([name, args.issue_number ?? args.pull_number ?? args.run_id ?? args.comment_id, args]);
  const open = prs.map((pr) => ({ number: pr.number, user: pr.author, head: { sha: 'abc', repo: { id: 1 } } }));
  const rest = {
    issues: {
      listForRepo: ({ labels }) => issues.filter((i) => (labels ? i.labels.some((l) => l.name === labels) : i.state === 'open')),
      listComments: () => comments, createComment: write('comment'), updateComment: write('edit'),
      addLabels: write('label'), removeLabel: write('unlabel'), update: write('close issue'),
    },
    pulls: {
      list: () => ({ data: open }), listFiles: () => files, update: write('close'),
      get: () => ({ data: { head: { sha: headNow ?? 'abc' } } }),
    },
    actions: { listWorkflowRunsForRepo: () => waiting, approveWorkflowRun: write('approve') },
    repos: { getCollaboratorPermissionLevel: ({ username }) => ({ data: { permission: username === 'maintainer' ? 'write' : 'read' } }) },
  };
  const github = {
    rest,
    paginate: async (method, options) => { const found = method(options); return found.data ?? found; },
    graphql: async (query, { number }) => ({ repository: number
      ? { pullRequest: prs.find((pr) => pr.number === number) } : { pullRequests: { nodes: prs } } }),
  };
  await run({ github, context: { repo: { owner: 'o', repo: 'r' }, payload }, core: { info() {} }, now: NOW });
  return writes;
}
const names = (writes) => writes.map(([name, number]) => `${name} ${number}`);
const finished = { workflow_run: { event: 'pull_request', name: 'Test', head_sha: 'abc', head_branch: 'b', head_repository: { owner: { login: 'sam' } } } };
const daily = { schedule: '0 7 * * *' };

test('one comment holds the to-do list and is updated', async () => {
  const prs = [pullRequest({ suites: LINT })];
  const [[action, number, { body }]] = await runBot({ payload: finished, prs });
  assert.deepEqual([action, number], ['comment', 7]);
  assert.match(body, /Automated account: contribution bot/);
  assert.deepEqual(await runBot({ payload: finished, prs, comments: [{ ...list(1), body }] }), []);
  assert.deepEqual(names(await runBot({ payload: finished, prs: [pullRequest()], comments: [{ ...list(1), body }] })), ['edit 5']);
  assert.deepEqual(await runBot({ payload: finished, prs: [pullRequest()] }), [], 'silent if all passes from the start');
});

test('drafts, GitHub apps, older commits and deleted forks are left alone', async () => {
  for (const more of [{ isDraft: true }, { author: { login: 'dependabot', __typename: 'Bot' } }, { author: null }]) {
    assert.deepEqual(await runBot({ payload: finished, prs: [pullRequest({ suites: LINT, ...more })] }), []);
  }
  for (const more of [{ head_sha: 'old' }, { head_repository: null }]) {
    const payload = { workflow_run: { ...finished.workflow_run, ...more } };
    assert.deepEqual(await runBot({ payload, prs: [pullRequest({ suites: LINT })] }), []);
  }
});

test('when main has moved, only pull requests with conflicts are told', async () => {
  const payload = { workflow_run: { event: 'push', name: 'PR Conflict Check' } };
  const prs = [pullRequest({ suites: LINT }), pullRequest({ number: 8, mergeable: 'CONFLICTING' })];
  assert.deepEqual(names(await runBot({ payload, prs })), ['comment 8']);
});

test('a review by a maintainer starts the time, one by anybody else does not', async () => {
  const prs = (login) => [pullRequest({ reviews: [review('CHANGES_REQUESTED', 9, login)] })];
  assert.deepEqual(names(await runBot({ payload: daily, prs: prs('maintainer') })), ['label 7', 'comment 7']);
  assert.deepEqual(await runBot({ payload: daily, prs: prs('stranger') }), []);
});

test('the daily run marks and closes, but not for maintainers', async () => {
  const late = { suites: LINT, staleSince: ago(8) };
  assert.deepEqual(names(await runBot({ payload: daily, prs: [pullRequest({ suites: LINT })], comments: [list(9)] })), ['label 7', 'comment 7']);
  assert.deepEqual(names(await runBot({ payload: daily, prs: [pullRequest(late)], comments: [list(19)] })), ['comment 7', 'close 7']);
  assert.deepEqual(await runBot({ payload: daily, prs: [pullRequest({ ...late, author: { login: 'maintainer', __typename: 'User' } })], comments: [list(19)] }), []);
});

const issue = (number, login, more = {}) =>
  ({ number, state: 'open', body: '', labels: [], user: { login, type: 'User' }, ...more });

test('who says it is automated gets the label once', async () => {
  const issues = [issue(1, 'agent', { body: LINE }), issue(2, 'agent', { body: LINE, labels: [{ name: 'automated' }] }), issue(3, 'sam')];
  assert.deepEqual(names(await runBot({ issues })), ['label 1']);
});

test('who hid it gets everything closed, and nobody else', async () => {
  const flag = { labels: [{ name: 'undisclosed automation' }] };
  const issues = [issue(1, 'agent', { ...flag, state: 'closed' }), issue(2, 'agent'), issue(3, 'agent', { pull_request: {} }), issue(4, 'sam')];
  assert.deepEqual(names(await runBot({ issues })), ['comment 2', 'close issue 2', 'comment 3', 'close 3']);
  assert.deepEqual(await runBot({ issues: [issue(5, 'maintainer', flag)] }), []);
});

test('waiting checks are approved only if it is safe', async () => {
  const waiting = [{ id: 11, head_sha: 'abc', head_repository: { id: 1 } }, { id: 12, head_sha: 'abc', head_repository: { id: 1 } },
    { id: 13, head_sha: 'old', head_repository: { id: 1 } }, { id: 14, head_sha: 'abc', head_repository: { id: 2 } }];
  const prs = [pullRequest()];
  assert.deepEqual(names(await runBot({ prs, waiting })), ['approve 11', 'approve 12']);
  assert.deepEqual(await runBot({ prs, waiting, files: [{ filename: '.github/workflows/x.yml' }] }), []);
  assert.deepEqual(await runBot({ prs, waiting, files: [] }), []);
  assert.deepEqual(await runBot({ prs, waiting, headNow: 'new' }), [], 'pushed in the meantime');
  const hidden = [issue(1, 'sam', { state: 'closed', labels: [{ name: 'undisclosed automation' }] })];
  assert.deepEqual(await runBot({ prs, waiting, issues: hidden }), []);
});
