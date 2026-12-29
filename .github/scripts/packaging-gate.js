// Waits until the app is packaged on every platform, and runs jobs again that got no machine.
// Started by .github/workflows/packaging-gate.yml.

const WORKFLOW = 'pack-electron.yml';
const MAX_ATTEMPTS = 4;
const MINUTE = 60 * 1000;
const FIND_RUN = 10; // minutes until the run has to exist

/** GitHub gives up on a job if it finds no free machine for 15 minutes or more, and reports it as cancelled. */
const gotNoMachine = (job) => job.conclusion === 'cancelled' && !job.runner_id;

/** What to do about the packaging: 'wait', 'again', 'pass' or 'fail'. Only a missing machine is a reason to try again. */
function decide(run, jobs) {
  if (run.status !== 'completed') return 'wait';
  const bad = jobs.filter((job) => job.conclusion !== 'success' && job.name !== 'publish'); // publish runs for releases only
  if (run.conclusion === 'success') return jobs.length > 0 && bad.length === 0 ? 'pass' : 'fail';
  // If somebody cancels the run, its conclusion is "cancelled" instead.
  const again = run.conclusion === 'failure' && bad.length > 0 && bad.every(gotNoMachine) && run.run_attempt < MAX_ATTEMPTS;
  return again ? 'again' : 'fail';
}

/** Wait for the packaging of the commit that started this workflow. Fails unless it succeeds. */
async function run({ github, context, core, sleep = (ms) => new Promise((done) => setTimeout(done, ms)) }) {
  const { owner, repo } = context.repo;
  const branch = context.ref.replace(/^refs\/(heads|tags)\//, '');
  let restarted = 0; // the last attempt that was followed by another one
  for (let minute = 0; ; minute += 1) {
    try {
      const { data } = await github.rest.actions.listWorkflowRuns({
        owner, repo, workflow_id: WORKFLOW, head_sha: context.sha, event: context.eventName });
      const latest = data.workflow_runs.find((r) => r.head_branch === branch);
      if (!latest && minute >= FIND_RUN) return core.setFailed(`${WORKFLOW} did not start for this commit.`);
      // Right after a restart, GitHub may still report the attempt before.
      if (latest && latest.run_attempt > restarted) {
        const jobs = latest.status !== 'completed' ? [] : await github.paginate(
          github.rest.actions.listJobsForWorkflowRun, { owner, repo, run_id: latest.id });
        const next = decide(latest, jobs);
        core.info(`Attempt ${latest.run_attempt}: ${latest.conclusion ?? latest.status}, next: ${next}`);
        if (next === 'pass') return undefined;
        if (next === 'fail') return core.setFailed(`The app was not packaged on every platform: ${latest.html_url}`);
        if (next === 'again') {
          // The queue deletes its branch when it no longer needs the result. Then leave the machines to others.
          const { data: refs } = await github.rest.git.listMatchingRefs({ owner, repo, ref: context.ref.replace(/^refs\//, '') });
          if (!refs.some((ref) => ref.ref === context.ref)) return core.setFailed('The merge queue no longer needs this result.');
          await github.rest.actions.reRunWorkflowFailedJobs({ owner, repo, run_id: latest.id });
          restarted = latest.run_attempt;
        }
      }
    } catch (error) {
      // GitHub may be unreachable for a while. Anything else would not go away by waiting.
      if (error.status && error.status < 500) throw error;
      core.warning(`GitHub did not answer: ${error.message}`);
    }
    await sleep(MINUTE);
  }
}

module.exports = { decide, run };
