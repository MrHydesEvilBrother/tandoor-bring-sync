'use strict';

// Executed only from the triggering main commit, never from the release branch.
const {assertReleasePR, RELEASE_BRANCH} = require('./verify-release-dispatch.cjs');
module.exports = async ({github, context}) => {
  if (!['push', 'workflow_dispatch'].includes(context.eventName) || context.ref !== 'refs/heads/main') {
    throw new Error('Release validation dispatch must run on main');
  }
  const repository = `${context.repo.owner}/${context.repo.repo}`;
  const {data: prs} = await github.rest.pulls.list({...context.repo, state:'open', base:'main',
    head:`${context.repo.owner}:${RELEASE_BRANCH}`, per_page:100});
  if (!prs.length) return 'No open release PR to validate';
  if (prs.length !== 1 || !Number.isSafeInteger(prs[0].number) || prs[0].number < 1) {
    throw new Error('Ambiguous release PR');
  }
  const pull_number = prs[0].number;
  const {data: pr} = await github.rest.pulls.get({...context.repo, pull_number});
  const expectedSha = pr.head.sha;
  if (!/^[a-f0-9]{40}$/.test(expectedSha || '')) throw new Error('Invalid release head SHA');
  assertReleasePR(pr, repository, expectedSha);
  const runs = await github.paginate(github.rest.actions.listWorkflowRuns, {...context.repo,
    workflow_id:'ci.yaml', branch:RELEASE_BRANCH, head_sha:expectedSha, per_page:100});
  // The dispatched workflow and its authorization guard must come from the
  // reviewed main policy, not edits on the release branch. PR tests still run
  // only in CI's read-only job, without repository secrets passed to them.
  for (const path of ['.github/workflows/ci.yaml', '.github/scripts/verify-release-dispatch.cjs']) {
    const {data: trusted} = await github.rest.repos.getContent({...context.repo, path, ref:context.sha});
    const {data: proposed} = await github.rest.repos.getContent({...context.repo, path, ref:expectedSha});
    if (trusted.type !== 'file' || proposed.type !== 'file' ||
        !/^[a-f0-9]{40}$/.test(trusted.sha || '') || trusted.sha !== proposed.sha) {
      throw new Error('Release validation policy differs from main; update the release PR first');
    }
  }
  // PR-event checks can belong to a test merge commit, so only exact-head
  // dispatch runs can replace this validation.
  if (runs.some(run => run.head_sha === expectedSha && run.head_branch === RELEASE_BRANCH &&
      run.event === 'workflow_dispatch' &&
      (run.status !== 'completed' || run.conclusion === 'success'))) {
    return `Validation already active or successful for release PR #${pull_number} at ${expectedSha}`;
  }
  // Recheck both mutable refs immediately before dispatch. Dispatch resolves a
  // branch, not an arbitrary commit; CI's before/after guards fence that race.
  const {data: main} = await github.rest.git.getRef({...context.repo, ref:'heads/main'});
  if (main.object.sha !== context.sha) throw new Error('Main advanced; let the newer release run dispatch');
  const {data: current} = await github.rest.pulls.get({...context.repo, pull_number});
  assertReleasePR(current, repository, expectedSha);
  await github.rest.actions.createWorkflowDispatch({...context.repo, workflow_id:'ci.yaml',
    ref:RELEASE_BRANCH, inputs:{release_pr:String(pull_number), expected_sha:expectedSha}});
  return `Dispatched validation for release PR #${pull_number} at ${expectedSha}`;
};
