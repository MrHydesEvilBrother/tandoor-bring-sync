'use strict';

const RELEASE_BRANCH = 'release-please--branches--main';
function assertReleasePR(pr, repository, expectedSha) {
  if (pr.state !== 'open' || pr.base.ref !== 'main' || pr.base.repo?.full_name !== repository ||
      pr.head.repo?.full_name !== repository || pr.head.sha !== expectedSha ||
      pr.head.ref !== RELEASE_BRANCH || pr.user?.id !== 41898282 ||
      pr.user?.login !== 'github-actions[bot]' || pr.user?.type !== 'Bot' ||
      !pr.labels.some(label => label.name === 'autorelease: pending')) {
    throw new Error('Expected the current head of an open, same-repository Release Please PR to main');
  }
}

// No writes: native workflow_dispatch checks belong to context.sha. Verify that
// SHA is the current head of the intended same-repository release PR.
module.exports = async ({github, context, expectedSha, prNumber}) => {
  if (context.eventName !== 'workflow_dispatch') throw new Error('Expected workflow_dispatch');
  if (!/^[1-9][0-9]*$/.test(prNumber || '')) throw new Error('A release PR number is required');
  if (!/^[a-f0-9]{40}$/.test(expectedSha || '')) throw new Error('A full expected head SHA is required');
  if (context.sha !== expectedSha || context.ref !== `refs/heads/${RELEASE_BRANCH}`) {
    throw new Error('Dispatch ref does not resolve to the expected release head SHA');
  }
  const {data: pr} = await github.rest.pulls.get({...context.repo, pull_number: Number(prNumber)});
  assertReleasePR(pr, `${context.repo.owner}/${context.repo.repo}`, expectedSha);
  return `Validated release PR #${prNumber} at ${expectedSha}`;
};
module.exports.assertReleasePR = assertReleasePR;
module.exports.RELEASE_BRANCH = RELEASE_BRANCH;
