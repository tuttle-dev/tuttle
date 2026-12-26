// Applies the rules of CONTRIBUTING.md to issues and pull requests.
// Started by .github/workflows/contribution-bot.yml.

const TODO_MARKER = '<!-- pr-todo -->';
const AUTOMATED = 'automated';
const UNDISCLOSED = 'undisclosed automation'; // set by maintainers only
const STALE = 'stale';
const HOUR = 60 * 60 * 1000;
const DAY = 24 * HOUR;
const CONTRIBUTOR = { days: 7, text: '1 week' };
const AUTOMATED_ACCOUNT = { days: 2, text: '2 days' };
const BOT = 'github-actions[bot]';
// The rules for automated accounts apply to this bot, too.
const SIGNATURE = '\n\n<sub>Automated account: contribution bot of this project, model: none (fixed rules)</sub>';

// CI, dependencies and build files: a maintainer looks at these before CI runs.
const NEEDS_A_LOOK = [
  /^(\.github|scripts|ui\/scripts|ui\/build)\//,
  /(^|\/)(pyproject\.toml|uv\.(lock|toml)|setup\.(py|cfg)|package(-lock)?\.json|\.npmrc|\.python-version|\.gitmodules|justfile)$/,
  /(^|\/)([^/]+\.config\.[cm]?[jt]s|tsconfig[^/]*\.json|[^/]+\.spec|\.pre-commit-config\.yaml)$/,
];
const ISSUE_LINK = /\b(fix(es|ed)?|close[sd]?|resolve[sd]?|part of):? +(#|https:\/\/github\.com\/\S+\/issues\/)\d+/i;

// ---- The rules, without access to GitHub ------------------------------------

/** What an automated account says about itself, or null: "Automated account: <what, by whom>, model: <model>". */
function disclosure(body) {
  const text = (body || '').replace(/<!--[\s\S]*?-->/g, '').replace(/^```[\s\S]*?^```/gm, '');
  const line = text.match(/^[ \t]*(?:[-*][ \t]+)?[*_]*Automated account:[*_]*[ \t]*([^\s<].*)$/im)?.[1];
  if (!line || /^(no|none|n\/a)(?![\w-])/i.test(line)) return null;
  return { model: /\bmodel:[*_]*[ \t]*[^\s<]/i.test(line) };
}

/** Whether CI may run on these changed files before a maintainer has looked at them. */
function isSafeToRun(files) {
  return files.every((file) =>
    [file.filename, file.previous_filename ?? ''].every((name) => !NEEDS_A_LOOK.some((pattern) => pattern.test(name))));
}

/** The latest run of each workflow: one runs again when the description is edited. */
function latestSuites(pr) {
  const latest = new Map();
  for (const suite of pr.commits.nodes[0].commit.checkSuites.nodes) {
    if (suite.workflowRun?.event !== 'pull_request') continue;
    const name = suite.workflowRun.workflow.name;
    if (!(latest.get(name)?.createdAt > suite.createdAt)) latest.set(name, suite);
  }
  return latest;
}

/** What to do when a check fails, by the check or by the step it failed at. */
function advice(docs) {
  const later = 'The remaining tests run once this passes.';
  return {
    'check-template':
      `Put the whole checklist of the [template](${docs}/.github/PULL_REQUEST_TEMPLATE.md?plain=1) in the ` +
      'description, with every item\'s text unchanged. Tick only what you did.',
    'check-app-tested':
      'Show in the description that you tested the change in the running app: under the heading ' +
      '`## Tested in the app`, your steps and what you saw, with a screenshot or video ' +
      `([how](${docs}/CONTRIBUTING.md#test-in-the-app)).`,
    'Lint with ruff':
      `Fix the code style: run \`uv run ruff check --fix .\` and \`uv run ruff format .\`, and commit the result. ${later}`,
    'TypeScript type-check': `Fix the type errors that \`cd ui && npx tsc --noEmit\` shows. ${later}`,
    'Test the UI with node:test': `Fix the failing UI tests: \`cd ui && npm test\`. ${later}`,
    'Test with pytest': 'Fix the failing Python tests: `uv run pytest`.',
  };
}

/** What the author has to do before the pull request can be merged, or null while the checks have not finished. */
function todoItems(pr, docs) {
  const latest = latestSuites(pr);
  const suites = [...latest.values()];
  // ACTION_REQUIRED: the run waits for approval.
  if (suites.some((s) => s.status !== 'COMPLETED' || s.conclusion === 'ACTION_REQUIRED')) return null;

  const conflicts = pr.mergeable === 'UNKNOWN'
    ? pr.commits.nodes[0].commit.status?.context?.state === 'FAILURE'
    : pr.mergeable === 'CONFLICTING';
  // GitHub runs no checks on a pull request with conflicts, so none may have run at all.
  if (!conflicts && !latest.has('Test')) return null;

  const items = [];
  const text = (pr.body || '').replace(/<!--[\s\S]*?-->/g, '');
  // GitHub links no issue to a pull request that is stacked on another one, so the text counts as well.
  if (pr.closingIssuesReferences.totalCount === 0 && !ISSUE_LINK.test(text)) {
    items.push('Link the issue in the description: `Fixes #123`, or `Part of #123`. If there is none yet, open one first.');
  }
  if (disclosure(pr.body)?.model === false) items.push('Name the model in the `Automated account:` line.');
  if (conflicts) items.push('Resolve the merge conflicts with `main`.');
  const known = advice(docs);
  for (const check of suites.flatMap((s) => s.checkRuns.nodes)) {
    if (!['FAILURE', 'TIMED_OUT'].includes(check.conclusion)) continue;
    const step = check.steps.nodes.find((s) => s.conclusion === 'FAILURE')?.name;
    const key = [check.name, step].find((name) => Object.hasOwn(known, name));
    items.push(`${key ? known[key] : 'Find out why this check fails.'} ([log](${check.url}))`);
  }
  return items;
}

const byMaintainer = (pr) => pr.maintainers.has(pr.author.login);
const hasLabel = (item, name) => (item.labels.nodes ?? item.labels).some((label) => label.name === name);
const limitFor = (pr) => (hasLabel(pr, AUTOMATED) || disclosure(pr.body) ? AUTOMATED_ACCOUNT : CONTRIBUTOR);

/** The comment with the to-do list. */
function todoComment(pr, items) {
  if (items.length === 0) return `${TODO_MARKER}\nAll checks pass now. Nothing is left to do before the review.${SIGNATURE}`;
  return [
    TODO_MARKER,
    `@${pr.author.login}, to get this pull request ready to merge:`,
    '',
    ...items.map((item) => `- ${item}`),
    '',
    'This list is updated when the checks have run again.' +
      (byMaintainer(pr) ? '' : ` Please push or reply within ${limitFor(pr).text}.`),
  ].join('\n') + SIGNATURE;
}

/**
 * What the deadline asks for now: 'stale', 'close', 'clear' (remove the label) or null.
 *
 * It is the author's turn while the to-do list has items, or when a reviewer
 * wrote last. The time counts from the last thing that happened on either side.
 */
function deadline(pr, comments, now) {
  const times = (values) => Math.max(0, ...values.filter(Boolean).map((value) => Date.parse(value)));
  const author = pr.author.login;
  const suites = [...latestSuites(pr).values()];
  const active = times([
    pr.createdAt,
    pr.lastEditedAt,
    suites.length ? suites.map((s) => s.createdAt).sort()[0] : pr.commits.nodes[0].commit.committedDate, // the push
    ...comments.filter((c) => c.user?.login === author).map((c) => c.created_at),
    ...pr.reviews.nodes.filter((r) => r.author?.login === author).map((r) => r.submittedAt),
  ]);

  // Only the latest review of each reviewer counts, and an approval asks for nothing.
  const latest = new Map();
  for (const review of pr.reviews.nodes) {
    if (review.author?.login !== author && pr.maintainers.has(review.author?.login) && review.submittedAt) {
      latest.set(review.author?.login, review);
    }
  }
  const reviewed = times([...latest.values()]
    .filter((r) => ['CHANGES_REQUESTED', 'COMMENTED'].includes(r.state)).map((r) => r.submittedAt));

  // The to-do list counts once it is posted. While checks run or wait for approval, there is none (null).
  const items = todoItems(pr, '');
  const list = items?.length > 0 && comments.find((c) => c.user?.login === BOT && c.body?.startsWith(TODO_MARKER));
  const authorsTurn = Boolean(list) || reviewed > active;
  const waitingSince = Math.max(active, reviewed, times([list?.updated_at]));

  // The daily run does not start at the same minute every day.
  const over = (since) => now - since >= limitFor(pr).days * DAY - HOUR;
  if (!hasLabel(pr, STALE)) return authorsTurn && over(waitingSince) ? 'stale' : null;
  const staleSince = times(pr.timelineItems.nodes.filter((e) => e.label.name === STALE).map((e) => e.createdAt));
  if (waitingSince > staleSince || (items && !authorsTurn)) return 'clear';
  return authorsTurn && over(staleSince) ? 'close' : null;
}

// ---- What the bot does on GitHub --------------------------------------------

const PULL_REQUEST = `query ($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      number state isDraft mergeable body createdAt lastEditedAt
      author { login __typename }
      labels(first: 30) { nodes { name } }
      closingIssuesReferences(first: 1) { totalCount }
      reviews(last: 50) { nodes { state submittedAt author { login __typename } } }
      timelineItems(last: 50, itemTypes: [LABELED_EVENT]) { nodes { ... on LabeledEvent { createdAt label { name } } } }
      commits(last: 1) { nodes { commit {
        committedDate
        status { context(name: "conflict-check") { state } }
        checkSuites(last: 60) { nodes {
          createdAt status conclusion
          workflowRun { event workflow { name } }
          checkRuns(first: 10, filterBy: { checkType: LATEST }) { nodes {
            name conclusion url
            steps(first: 30) { nodes { name conclusion } }
          } }
        } }
      } } }
    }
  }
}`;

async function run({ github, context, core, now = Date.now() }) {
  const repo = context.repo;
  const docs = `https://github.com/${repo.owner}/${repo.repo}/blob/main`;
  const { rest } = github;

  const list = (method, options) => github.paginate(method, { ...repo, per_page: 100, ...options });
  const comment = (number, body) => rest.issues.createComment({ ...repo, issue_number: number, body: body + SIGNATURE });
  const label = (number, name) => rest.issues.addLabels({ ...repo, issue_number: number, labels: [name] });
  const commentsOf = (number) => list(rest.issues.listComments, { issue_number: number });

  const permissions = new Map();
  /**
   * Whether an account can push to the repository. The author association does
   * not tell: private members of the organization look like anybody else to a workflow.
   */
  async function isMaintainer(login) {
    if (!permissions.has(login)) {
      const { data } = await rest.repos.getCollaboratorPermissionLevel({ ...repo, username: login });
      permissions.set(login, ['admin', 'write'].includes(data.permission));
    }
    return permissions.get(login);
  }

  /** The pull request, or null if the rules don't apply: closed, a draft, or opened by a GitHub app. */
  async function load(number) {
    const { repository } = await github.graphql(PULL_REQUEST, { ...repo, number });
    const pr = repository.pullRequest;
    if (pr.state !== 'OPEN' || pr.isDraft || pr.author?.__typename !== 'User') return null;
    pr.maintainers = new Set();
    const reviewers = pr.reviews.nodes.filter((r) => r.author?.__typename === 'User').map((r) => r.author.login);
    for (const login of [pr.author.login, ...reviewers]) if (await isMaintainer(login)) pr.maintainers.add(login);
    return pr;
  }

  async function updateTodo(number) {
    const pr = await load(number);
    const items = pr && todoItems(pr, docs);
    if (!items) return;
    const posted = (await commentsOf(number)).find((c) => c.user?.login === BOT && c.body?.startsWith(TODO_MARKER));
    if (items.length === 0 && !posted) return;
    const body = todoComment(pr, items);
    if (posted?.body === body) return;
    if (posted) await rest.issues.updateComment({ ...repo, comment_id: posted.id, body });
    else await rest.issues.createComment({ ...repo, issue_number: number, body });
    core.info(`#${number}: ${items.length} to do`);
  }

  async function enforceDeadline(number) {
    const pr = await load(number);
    if (!pr || byMaintainer(pr)) return;
    const step = deadline(pr, await commentsOf(number), now);
    const { text } = limitFor(pr);
    if (step === 'clear') {
      await rest.issues.removeLabel({ ...repo, issue_number: number, name: STALE });
    } else if (step === 'stale') {
      await label(number, STALE);
      await comment(number, `@${pr.author.login}, this pull request has been waiting for you for ${text}. ` +
        `Without a push or reply, it will be closed in ${text}.`);
    } else if (step === 'close') {
      await comment(number, `Closed, as there was no push or reply for another ${text}. ` +
        'If you want to continue, say so here, and a maintainer can reopen it.');
      await rest.pulls.update({ ...repo, pull_number: number, state: 'closed' });
    }
    if (step) core.info(`#${number}: ${step}`);
  }

  /** Label those who say they are automated, and close everything of those who hid it. */
  async function applyDisclosure() {
    const flagged = await list(rest.issues.listForRepo, { state: 'all', labels: UNDISCLOSED });
    const rejected = new Set();
    for (const { user } of flagged) if (user && !(user.type === 'User' && await isMaintainer(user.login))) rejected.add(user.login);
    for (const item of await list(rest.issues.listForRepo, { state: 'open' })) {
      const number = item.number;
      if (rejected.has(item.user?.login)) {
        await comment(number, `@${item.user.login}, this account made automated submissions without saying so. ` +
          `Under our [rules for automated accounts](${docs}/CONTRIBUTING.md#automated-accounts), all of its submissions ` +
          'are closed. If this is a mistake, reply here, and a maintainer will look at it.');
        if (item.pull_request) await rest.pulls.update({ ...repo, pull_number: number, state: 'closed' });
        else await rest.issues.update({ ...repo, issue_number: number, state: 'closed', state_reason: 'not_planned' });
        core.info(`#${number}: rejected`);
      } else if (disclosure(item.body) && !hasLabel(item, AUTOMATED)) {
        await label(number, AUTOMATED);
        core.info(`#${number}: automated`);
      }
    }
    return rejected;
  }

  /** Start CI for first-time contributors, unless a maintainer has to look at the change first. */
  async function approveRuns(rejected) {
    const waiting = await list(rest.actions.listWorkflowRunsForRepo, { event: 'pull_request', status: 'action_required' });
    if (waiting.length === 0) return;
    for (const pr of await list(rest.pulls.list, { state: 'open' })) {
      const runs = waiting.filter((r) => r.head_sha === pr.head.sha && r.head_repository?.id === pr.head.repo?.id);
      if (runs.length === 0 || !pr.head.repo || rejected.has(pr.user?.login)) continue;
      const files = await list(rest.pulls.listFiles, { pull_number: pr.number });
      // GitHub lists 3000 files at most.
      if (files.length === 0 || files.length >= 3000 || !isSafeToRun(files)) {
        core.info(`#${pr.number}: a maintainer has to approve the checks`);
        continue;
      }
      // A push in the meantime means that these files are not the ones the runs would use.
      const { data: current } = await rest.pulls.get({ ...repo, pull_number: pr.number });
      if (current.head.sha !== pr.head.sha) continue;
      for (const { id } of runs) await rest.actions.approveWorkflowRun({ ...repo, run_id: id });
      core.info(`#${pr.number}: ${runs.length} checks approved`);
    }
  }

  const finished = context.payload.workflow_run;
  if (finished?.event === 'pull_request') {
    if (!finished.head_repository) return; // the fork was deleted
    // The event does not name the pull request if it comes from a fork.
    const { data: prs } = await rest.pulls.list({
      ...repo, state: 'open', head: `${finished.head_repository.owner.login}:${finished.head_branch}`,
    });
    for (const pr of prs) if (pr.head.sha === finished.head_sha) await updateTodo(pr.number);
  } else if (finished?.name === 'PR Conflict Check') {
    // main has moved: tell those whose pull request has conflicts now.
    const { repository } = await github.graphql(
      `query ($owner: String!, $repo: String!) { repository(owner: $owner, name: $repo) {
        pullRequests(states: OPEN, first: 100) { nodes { number mergeable } }
      } }`, repo);
    for (const pr of repository.pullRequests.nodes) if (pr.mergeable === 'CONFLICTING') await updateTodo(pr.number);
  } else if (context.payload.schedule === '0 7 * * *') {
    for (const pr of await list(rest.pulls.list, { state: 'open' })) await enforceDeadline(pr.number);
  } else if (!finished) {
    await approveRuns(await applyDisclosure());
  }
}

module.exports = { run, disclosure, isSafeToRun, todoItems, todoComment, deadline };
