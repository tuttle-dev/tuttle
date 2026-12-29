// Run with: node --test .github/scripts/packaging-gate.test.js
const test = require('node:test');
const assert = require('node:assert/strict');
const { decide, onlyDocumentation, run } = require('./packaging-gate.js');

const job = (name, conclusion, runner_id = 7) => ({ name, conclusion, runner_id });
const OTHERS = ['windows', 'linux-x64', 'linux-arm64'].map((platform) => job(`build (${platform})`, 'success'));
const PUBLISH = job('publish', 'skipped', 0); // as in the merge queue
const jobs = (mac, runner) => [...OTHERS, job('build (macos-arm64)', mac, runner), PUBLISH];
const attempt = (n, conclusion, status = 'completed') => ({
  id: 1, head_branch: 'queue/pr-1', run_attempt: n, status, conclusion, html_url: 'https://github.com/x/runs/1' });

test('the gate passes only if the app was packaged on every platform', () => {
  assert.equal(decide(attempt(1, 'success'), jobs('success')), 'pass');
  assert.equal(decide(attempt(4, 'success'), jobs('success')), 'pass');
  assert.equal(decide(attempt(1, 'success'), jobs('skipped', 0)), 'fail', 'somebody switched a platform off');
  assert.equal(decide(attempt(1, 'success'), []), 'fail');
  assert.equal(decide(attempt(1, null, 'in_progress'), []), 'wait');
});

test('only a missing machine is a reason to try again, up to four times', () => {
  assert.equal(decide(attempt(1, 'failure'), jobs('cancelled', 0)), 'again');
  assert.equal(decide(attempt(3, 'failure'), jobs('cancelled', 0)), 'again');
  assert.equal(decide(attempt(4, 'failure'), jobs('cancelled', 0)), 'fail');
  assert.equal(decide(attempt(1, 'failure'), jobs('failure')), 'fail');
  assert.equal(decide(attempt(1, 'failure'), jobs('cancelled')), 'fail', 'it had a machine');
  assert.equal(decide(attempt(1, 'cancelled'), jobs('cancelled', 0)), 'fail', 'somebody cancelled the run');
  assert.equal(decide(attempt(1, 'failure'), [job('build (windows)', 'failure'), ...jobs('cancelled', 0)]), 'fail', 'Windows fails again anyway');
  assert.equal(decide(attempt(1, 'startup_failure'), []), 'fail', 'the workflow is not valid');
  assert.equal(decide(attempt(1, 'failure'), [...jobs('success').slice(0, 4), job('publish', 'failure')]), 'fail');
});

/** What the rule says about an entry of the merge queue with these changed files, given as [name, status]. */
const isDocumentation = (files, { status = 'ahead', payload = { merge_group: { base_sha: 'a', head_sha: 'b' } } } = {}) => {
  const compareCommitsWithBasehead = async ({ basehead }) => {
    assert.equal(basehead, 'a...b');
    if (!files) throw new Error('x');
    return { data: { status, files: files.map(([filename, change = 'modified']) => ({ filename, status: change })) } };
  };
  return onlyDocumentation({
    github: { rest: { repos: { compareCommitsWithBasehead } } }, context: { repo: { owner: 'o', repo: 'r' }, payload }, core: { warning() {} } });
};

test('nothing is packaged if only the text of Markdown files changed', async () => {
  assert.equal(await isDocumentation([['CONTRIBUTING.md'], ['.ai/rules/new.md', 'added']]), true);
  assert.equal(await isDocumentation([['CONTRIBUTING.md'], ['.github/workflows/pack-electron.yml']]), false);
  assert.equal(await isDocumentation([['tuttle/readme.md.py']]), false);
  assert.equal(await isDocumentation([['README.md', 'removed']]), false, 'the build needs it');
  assert.equal(await isDocumentation([['app.md', 'renamed']]), false, 'it may have been code');
});

test('if in doubt, the app is packaged', async () => {
  assert.equal(await isDocumentation(null), false, 'GitHub did not answer');
  assert.equal(await isDocumentation([]), false);
  assert.equal(await isDocumentation(Array(300).fill(['a.md'])), false, 'there may be more files');
  assert.equal(await isDocumentation([['a.md']], { status: 'diverged' }), false);
  assert.equal(await isDocumentation([['a.md']], { payload: { ref: 'refs/tags/v1' } }), false, 'a release');
});

/** Run the gate against what GitHub reports minute by minute. The last answer stays. */
async function runGate(answers, { inQueue = true, files = ['tuttle/a.py'] } = {}) {
  const log = { failed: null, restarts: 0, minutes: 0 };
  const listJobsForWorkflowRun = () => {};
  let latest;
  const actions = {
    listWorkflowRuns: async () => {
      latest = answers[Math.min(log.minutes, answers.length - 1)];
      if (latest instanceof Error) throw latest;
      return { data: { workflow_runs: [{ ...attempt(1, 'success'), head_branch: 'other' }, ...(latest ? [latest] : [])] } };
    },
    listJobsForWorkflowRun,
    reRunWorkflowFailedJobs: async () => { log.restarts += 1; },
  };
  const repos = { compareCommitsWithBasehead: async () => ({ data: { status: 'ahead', files: files.map((filename) => ({ filename, status: 'modified' })) } }) };
  const git = { listMatchingRefs: async () => ({ data: inQueue ? [{ ref: 'refs/heads/queue/pr-1' }] : [{ ref: 'refs/heads/queue/pr-10' }] }) };
  await run({
    github: { rest: { actions, git, repos }, paginate: async (method) => { assert.equal(method, listJobsForWorkflowRun); return latest.jobs; } },
    context: { repo: { owner: 'o', repo: 'r' }, ref: 'refs/heads/queue/pr-1', sha: 'abc', eventName: 'merge_group',
      payload: { merge_group: { base_sha: 'a', head_sha: 'abc' } } },
    core: { info() {}, warning() {}, setFailed: (text) => { log.failed = text; } },
    sleep: async () => { log.minutes += 1; assert.ok(log.minutes < 100, 'waits forever'); },
  });
  return log;
}
const NO_MAC = { ...attempt(1, 'failure'), jobs: jobs('cancelled', 0) };

test('a job that got no machine runs again, once for each attempt', async () => {
  const done = { ...attempt(2, 'success'), jobs: jobs('success') };
  const log = await runGate([undefined, attempt(1, null, 'queued'), NO_MAC, NO_MAC, attempt(2, null, 'in_progress'), done]);
  assert.deepEqual(log, { failed: null, restarts: 1, minutes: 5 }, 'GitHub may report the old attempt for a while');
});

test('after four attempts without a machine, the gate fails', async () => {
  const log = await runGate([1, 2, 3, 4].map((n) => ({ ...NO_MAC, run_attempt: n })));
  assert.equal(log.restarts, 3);
  assert.match(log.failed, /not packaged on every platform.*runs\/1/);
});

test('the gate does not wait for the packaging if only documentation changed', async () => {
  assert.deepEqual(await runGate([undefined], { files: ['README.md'] }), { failed: null, restarts: 0, minutes: 0 });
});

test('nothing runs again for an entry that left the merge queue', async () => {
  const log = await runGate([NO_MAC], { inQueue: false });
  assert.equal(log.restarts, 0);
  assert.match(log.failed, /no longer needs/);
});

test('the gate survives an outage of GitHub, but not a missing workflow or permission', async () => {
  const error = (status) => Object.assign(new Error('x'), { status });
  const done = { ...attempt(1, 'success'), jobs: jobs('success') };
  assert.equal((await runGate([error(502), error(undefined), done])).failed, null);
  await assert.rejects(runGate([error(403)]));
  assert.match((await runGate([undefined])).failed, /did not start/);
});
