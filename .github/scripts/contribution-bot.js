// Applies the rules of CONTRIBUTING.md to issues and pull requests.
// Started by .github/workflows/contribution-bot.yml.

const TODO_MARKER = '<!-- pr-todo -->';
const QUEUE_MARKER = '<!-- merge-queue -->';
const AUTOMATED = 'automated';
const UNDISCLOSED = 'undisclosed automation'; // set by maintainers only
const STALE = 'stale';
const DAILY = '0 7 * * *'; // as in the workflow
const HOUR = 60 * 60 * 1000;
const DAY = 24 * HOUR;
const CONTRIBUTOR = { days: 7, text: '1 week' };
const AUTOMATED_ACCOUNT = { days: 2, text: '2 days' };
const BOT = 'github-actions[bot]';
const GATE = 'Core smoke gate'; // the required check that only sums up other jobs
// More than this in one day looks like a mistake of the bot, so it closes none.
const MAX_CLOSED_PER_DAY = 5;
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
      `Complete the pre-flight checklist in the description: copy every item of the [template](${docs}/.github/PULL_REQUEST_TEMPLATE.md?plain=1) ` +
      'unchanged, do every one of them, and tick them all. The log names what is missing.',
    'Lint with ruff':
      `Fix the code style: run \`uv run ruff check --fix .\` and \`uv run ruff format .\`, and commit the result. ${later}`,
    'TypeScript type-check': `Fix the type errors that \`cd ui && npx tsc --noEmit\` shows. ${later}`,
    'Test the UI with node:test': `Fix the failing UI tests: \`cd ui && npm test\`. ${later}`,
    'Test with pytest': 'Fix the failing Python tests: `uv run pytest`.',
    'Build Python core (PyInstaller)': 'Fix the build of the Python core: `uv sync --group build && just build-core`.',
    'Smoke-test core (every domain bundled)': 'Fix what the smoke test of the bundled core reports: `uv sync --group build && just build-core smoke-core`.',
  };
}

/** The advice for a failed check, by its name or by the step it failed at, if there is any. */
function adviceFor(check, known) {
  const step = check.steps.nodes.find((s) => s.conclusion === 'FAILURE')?.name;
  const key = [check.name, step].find((name) => Object.hasOwn(known, name));
  return key && known[key];
}

/** The to-do items for failed checks, one for each thing to fix. Their names and output are never copied. */
function checkItems(checks, known) {
  const logs = new Map();
  for (const check of checks) {
    const text = adviceFor(check, known) ?? 'Find out why this check fails.';
    logs.set(text, [...(logs.get(text) ?? []), `[log](${check.url})`]);
  }
  return [...logs].map(([text, links]) => `${text} (${links.join(', ')})`);
}

/** What the author has to do before the pull request can be merged, or null while the checks have not finished. */
function todoItems(pr, docs) {
  const latest = latestSuites(pr);
  const suites = [...latest.values()];
  // Others wait for approval (ACTION_REQUIRED) or were cancelled, which says nothing about the change.
  const failed = (conclusion) => ['FAILURE', 'TIMED_OUT'].includes(conclusion);
  const finished = (s) => s.status === 'COMPLETED' && (failed(s.conclusion) || ['SUCCESS', 'SKIPPED', 'NEUTRAL'].includes(s.conclusion));
  if (!suites.every(finished)) return null;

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
  if (conflicts) items.push(`Resolve the merge conflicts with \`${pr.baseRefName}\`.`);
  const known = advice(docs);
  for (const suite of suites.filter((s) => failed(s.conclusion))) {
    // The gate only sums up the other jobs of its workflow.
    const checks = suite.checkRuns.nodes.filter((check) => failed(check.conclusion) && check.name !== GATE);
    // GitHub had no machine for a job.
    if (checks.length === 0 && suite.checkRuns.nodes.some((check) => check.conclusion === 'CANCELLED')) continue;
    if (checks.length === 0) items.push(`Find out why a check fails. ([checks](${pr.url}/checks))`);
    items.push(...checkItems(checks, known));
  }
  return items;
}

const byMaintainer = (pr) => pr.maintainers.has(pr.author.login);
const hasLabel = (item, name) => (item.labels.nodes ?? item.labels).some((label) => label.name === name);
const limitFor = (pr) => (hasLabel(pr, AUTOMATED) || disclosure(pr.body) ? AUTOMATED_ACCOUNT : CONTRIBUTOR);

/** The comment with the to-do list. */
function todoComment(pr, items) {
  if (items.length === 0) return `${TODO_MARKER}\nNothing is left to do before the review.${SIGNATURE}`;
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

/** The jobs that made the merge queue give up: the required checks, and for the gate the packaging jobs that it sums up. */
function queueCulprits(commit) {
  const suites = commit?.checkSuites.nodes ?? [];
  const bad = (suite) => suite.checkRuns.nodes.filter((check) => check.conclusion && !['SUCCESS', 'SKIPPED', 'NEUTRAL'].includes(check.conclusion));
  // The packaging is a workflow of its own, see packaging-gate.yml.
  const packaging = suites.filter((suite) => suite.workflowRun?.workflow.name === 'Pack Electron App').flatMap(bad);
  return suites.flatMap((suite) => {
    const required = bad(suite).filter((check) => check.isRequired);
    if (!required.some((check) => check.name === GATE)) return required;
    const jobs = [...bad(suite), ...packaging].filter((check) => check.name !== GATE);
    return jobs.length > 0 ? jobs : required;
  });
}

/**
 * The comment that says why the merge queue removed a pull request and what to
 * do now, or null if there is nothing to say: it was merged, is in the queue
 * again, or somebody took it out by hand.
 */
function queueComment(pr, docs) {
  const removal = pr.timelineItems.nodes.at(-1);
  if (pr.state !== 'OPEN' || removal?.__typename !== 'RemovedFromMergeQueueEvent') return null;
  if (removal.reason === 'merged' || removal.actor?.__typename !== 'Bot') return null;

  // The queue merges into main, also if the pull request is stacked on another one.
  // Contributors can't use the queue, so only whoever added it is asked to do so again.
  const added = pr.timelineItems.nodes.findLast((e) => e.__typename === 'AddedToMergeQueueEvent')?.actor?.login ?? pr.author?.login;
  const author = pr.author?.__typename === 'User' ? pr.author.login : added;
  const again = 'Add the pull request to the queue again.';
  const thenAgain = added === author ? 'Then add the pull request to the queue again.' : `Then @${added} can add the pull request to the queue again.`;
  const comment = (login, items, note) => [
    QUEUE_MARKER, `@${login}, the merge queue removed this pull request. To get it merged:`, '',
    ...items.map((item) => `- ${item}`), ...(note ? ['', note] : []),
  ].join('\n') + SIGNATURE;

  if (removal.reason === 'merge_conflict') return comment(author, ['Resolve the merge conflicts with `main`.', thenAgain]);
  if (removal.reason === 'stack_invalidated') {
    return comment(added, ['The queue removed a pull request that this one is stacked on. Add that one again first, then this one.']);
  }
  const culprits = removal.reason === 'failed_checks' ? queueCulprits(removal.beforeCommit) : [];
  const failed = culprits.filter((check) => ['FAILURE', 'TIMED_OUT'].includes(check.conclusion));
  if (failed.length > 0) {
    const known = advice(docs);
    // The author fixes the tests and the smoke test, a maintainer what fails only when the app is packaged.
    const forAuthor = failed.filter((check) => adviceFor(check, known) || (check.isRequired && check.name !== GATE));
    if (forAuthor.length === 0) {
      return comment(added, [...checkItems(failed, known), again],
        'This is up to the maintainers: neither the tests nor the smoke test failed.');
    }
    return comment(author, [...checkItems(forAuthor, known), thenAgain],
      'The queue tests the change together with the current `main`. To see the failure on the branch, merge `main` into it.');
  }
  const noRunner = culprits.find((check) => check.annotations.nodes.some((a) => a.message.includes('not acquired by Runner')));
  if (noRunner) {
    return comment(added, [`${again} The change is not the cause: GitHub had no free machine to run a check. ([log](${noRunner.url}))`]);
  }
  if (culprits.length > 0) return comment(added, [`${again} A check was cancelled before it had a result. ([log](${culprits[0].url}))`]);
  return comment(added, [`Find out why. GitHub only gives the reason \`${removal.reason}\`.`, again]);
}

/**
 * What the deadline asks for now: 'stale', 'close', 'clear' (remove the label) or null.
 *
 * It is the author's turn while the to-do list has items, or when a reviewer
 * wrote last. The time counts from the last thing that anybody did, which
 * includes a comment by a maintainer and taking the label off.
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
  const labels = (type) => pr.timelineItems.nodes.filter((e) => e.__typename === type && e.label.name === STALE).map((e) => e.createdAt);
  const discussed = comments.filter((c) => c.user?.type === 'User').map((c) => c.created_at);
  const waitingSince = Math.max(active, reviewed, times([list?.updated_at, ...discussed, ...labels('UnlabeledEvent')]));

  // The daily run does not start at the same minute every day.
  const over = (since) => now - since >= limitFor(pr).days * DAY - HOUR;
  if (!hasLabel(pr, STALE)) return authorsTurn && over(waitingSince) ? 'stale' : null;
  const staleSince = times(labels('LabeledEvent'));
  if (waitingSince > staleSince || (items && !authorsTurn)) return 'clear';
  return authorsTurn && over(staleSince) ? 'close' : null;
}

// ---- What the bot does on GitHub --------------------------------------------

const PULL_REQUEST = `query ($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      number url state isDraft mergeable baseRefName body createdAt lastEditedAt
      author { login __typename }
      labels(first: 30) { nodes { name } }
      closingIssuesReferences(first: 1) { totalCount }
      reviews(last: 50) { nodes { state submittedAt author { login __typename } } }
      timelineItems(last: 50, itemTypes: [LABELED_EVENT, UNLABELED_EVENT]) { nodes {
        __typename
        ... on LabeledEvent { createdAt label { name } }
        ... on UnlabeledEvent { createdAt label { name } }
      } }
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

// The last two events are the latest removal and how the pull request got into the queue.
const QUEUE_REMOVAL = `query ($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      number state
      author { login __typename }
      timelineItems(last: 2, itemTypes: [ADDED_TO_MERGE_QUEUE_EVENT, REMOVED_FROM_MERGE_QUEUE_EVENT]) { nodes {
        __typename
        ... on AddedToMergeQueueEvent { actor { login } }
        ... on RemovedFromMergeQueueEvent { createdAt reason actor { __typename } beforeCommit {
          checkSuites(last: 30) { nodes { workflowRun { workflow { name } } checkRuns(first: 20, filterBy: { checkType: LATEST }) { nodes {
            name conclusion url isRequired(pullRequestNumber: $number)
            annotations(first: 10) { nodes { message } }
            steps(first: 30) { nodes { name conclusion } }
          } } } }
        } }
      } }
    }
  }
}`;

async function run({ github, context, core, now = Date.now() }) {
  const repo = context.repo;
  const docs = `https://github.com/${repo.owner}/${repo.repo}/blob/main`;
  const { rest } = github;
  const { payload } = context;

  // Started by hand, it only shows what it would do, unless told otherwise on the default branch.
  const manual = context.eventName === 'workflow_dispatch';
  const dryRun = manual && (payload.inputs?.['dry-run'] !== 'false' || context.ref !== `refs/heads/${payload.repository.default_branch}`);

  /** Every change on GitHub goes through here. */
  async function act(text, ...changes) {
    core.info(`${dryRun ? 'Would do: ' : ''}${text}`);
    if (!dryRun) for (const change of changes) await change();
  }

  let failures = 0;
  /** Do the work for each item. A failure must not keep the others from their turn. */
  async function each(items, work) {
    for (const item of items) {
      try {
        await work(item);
      } catch (error) {
        failures += 1;
        core.error(`#${item.number}: ${error.message}`);
      }
    }
  }

  const list = (method, options) => github.paginate(method, { ...repo, per_page: 100, ...options });
  const comment = (number, body) => () => rest.issues.createComment({ ...repo, issue_number: number, body: body + SIGNATURE });
  const label = (number, name) => () => rest.issues.addLabels({ ...repo, issue_number: number, labels: [name] });
  const closePull = (number) => () => rest.pulls.update({ ...repo, pull_number: number, state: 'closed' });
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

  /** Post the to-do list or bring it up to date. Returns whether it changed. */
  async function updateTodo(pr, comments) {
    const items = todoItems(pr, docs);
    const posted = comments.find((c) => c.user?.login === BOT && c.body?.startsWith(TODO_MARKER));
    if (!items || (items.length === 0 && !posted)) return false;
    const body = todoComment(pr, items);
    if (posted?.body === body) return false;
    await act(`#${pr.number} by ${pr.author.login}${byMaintainer(pr) ? ' (maintainer)' : ''}: list ${items.length} to do`, () => (posted
      ? rest.issues.updateComment({ ...repo, comment_id: posted.id, body })
      : rest.issues.createComment({ ...repo, issue_number: pr.number, body })));
    return true;
  }

  async function checksFinished({ number }) {
    const pr = await load(number);
    if (pr) await updateTodo(pr, await commentsOf(number));
  }

  /** Say once why the merge queue removed a pull request. A new comment, so that GitHub notifies about it. */
  async function explainRemoval({ number }) {
    const { repository } = await github.graphql(QUEUE_REMOVAL, { ...repo, number });
    const body = queueComment(repository.pullRequest, docs);
    if (!body) return;
    const { createdAt } = repository.pullRequest.timelineItems.nodes.at(-1);
    const said = (c) => c.user?.login === BOT && c.body?.startsWith(QUEUE_MARKER) && Date.parse(c.created_at) >= Date.parse(createdAt);
    if ((await commentsOf(number)).some(said)) return;
    await act(`#${number}: say why the merge queue removed it\n${body}`, () => rest.issues.createComment({ ...repo, issue_number: number, body }));
  }

  /** Repair what missed an event, and apply the deadlines. */
  async function daily() {
    const overdue = [];
    const open = await list(rest.pulls.list, { state: 'open' });
    await each(open, explainRemoval);
    await each(open, async ({ number }) => {
      const pr = await load(number);
      if (!pr) return;
      const comments = await commentsOf(number);
      if (await updateTodo(pr, comments) || byMaintainer(pr)) return;
      const step = deadline(pr, comments, now);
      const { text } = limitFor(pr);
      if (step === 'clear') {
        await act(`#${number}: not stale any more`, () => rest.issues.removeLabel({ ...repo, issue_number: number, name: STALE }));
      } else if (step === 'stale') {
        // The label comes last: without the notice, the time must not start.
        await act(`#${number}: stale`, comment(number, `@${pr.author.login}, this pull request has been waiting for you for ${text}. ` +
          `Without a push or reply, it will be closed in ${text}.`), label(number, STALE));
      } else if (step === 'close') overdue.push({ number, text });
    });
    if (overdue.length > MAX_CLOSED_PER_DAY) {
      throw new Error(`${overdue.length} pull requests are overdue, so none was closed. A maintainer has to check them: ` +
        overdue.map(({ number }) => `#${number}`).join(', '));
    }
    await each(overdue, ({ number, text }) => act(`#${number}: close`, closePull(number), comment(number,
      `Closed, as there was no push or reply for another ${text}. If you want to continue, say so here, and a maintainer can reopen it.`)));
  }

  /** Label those who say they are automated, and close everything of those who hid it. */
  async function applyDisclosure() {
    const flagged = await list(rest.issues.listForRepo, { state: 'all', labels: UNDISCLOSED });
    const rejected = new Set();
    for (const { user } of flagged) if (user && !(user.type === 'User' && await isMaintainer(user.login))) rejected.add(user.login);
    await each(await list(rest.issues.listForRepo, { state: 'open' }), async (item) => {
      const number = item.number;
      if (rejected.has(item.user?.login)) {
        // Closed first: a failure after that can't repeat the comment every time.
        await act(`#${number}: reject`, item.pull_request ? closePull(number)
          : () => rest.issues.update({ ...repo, issue_number: number, state: 'closed', state_reason: 'not_planned' }),
        comment(number, `@${item.user.login}, this account made automated submissions without saying so. ` +
          `Under our [rules for automated accounts](${docs}/CONTRIBUTING.md#automated-accounts), all of its submissions ` +
          'are closed. If this is a mistake, reply here, and a maintainer will look at it.'));
      } else if (disclosure(item.body) && !hasLabel(item, AUTOMATED)) {
        await act(`#${number}: label as automated`, label(number, AUTOMATED));
      }
    });
    return rejected;
  }

  /** Start CI for first-time contributors, unless a maintainer has to look at the change first. */
  async function approveRuns(rejected) {
    const waiting = await list(rest.actions.listWorkflowRunsForRepo, { event: 'pull_request', status: 'action_required' });
    if (waiting.length === 0) return;
    await each(await list(rest.pulls.list, { state: 'open' }), async (pr) => {
      const runs = waiting.filter((r) => r.head_sha === pr.head.sha && r.head_repository?.id === pr.head.repo?.id);
      if (runs.length === 0 || !pr.head.repo || rejected.has(pr.user?.login)) return;
      const files = await list(rest.pulls.listFiles, { pull_number: pr.number });
      // GitHub lists 3000 files at most.
      if (files.length === 0 || files.length >= 3000 || !isSafeToRun(files)) {
        core.info(`#${pr.number}: a maintainer has to approve the checks`);
        return;
      }
      // A push in the meantime means that these files are not the ones the runs would use.
      const { data: current } = await rest.pulls.get({ ...repo, pull_number: pr.number });
      if (current.head.sha !== pr.head.sha) return;
      await act(`#${pr.number}: approve ${runs.length} checks`,
        ...runs.map(({ id }) => () => rest.actions.approveWorkflowRun({ ...repo, run_id: id })));
    });
  }

  const finished = payload.workflow_run;
  if (payload.action === 'dequeued') {
    await each([payload.pull_request], explainRemoval);
  } else if (finished?.event === 'pull_request') {
    if (!finished.head_repository) return; // the fork was deleted
    // The event does not name the pull request if it comes from a fork.
    const { data: prs } = await rest.pulls.list({
      ...repo, state: 'open', head: `${finished.head_repository.owner.login}:${finished.head_branch}`,
    });
    await each(prs.filter((pr) => pr.head.sha === finished.head_sha), checksFinished);
  } else if (finished?.name === 'PR Conflict Check') {
    // main has moved: tell those whose pull request has conflicts now.
    const { repository } = await github.graphql(
      `query ($owner: String!, $repo: String!) { repository(owner: $owner, name: $repo) {
        pullRequests(states: OPEN, first: 100) { nodes { number mergeable } }
      } }`, repo);
    await each(repository.pullRequests.nodes.filter((pr) => pr.mergeable === 'CONFLICTING'), checksFinished);
  } else if (!finished) {
    if (payload.schedule !== DAILY) await approveRuns(await applyDisclosure());
    if (payload.schedule === DAILY || manual) await daily();
  }
  if (failures > 0) core.setFailed(`${failures} could not be handled, see above.`);
}

module.exports = { run, disclosure, isSafeToRun, todoItems, todoComment, queueComment, deadline };
