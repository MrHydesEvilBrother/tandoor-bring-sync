'use strict';
// Trusted main policy only. Reads metadata/files, never executes selected source.
const {setTimeout: sleep} = require('node:timers/promises');
const IMAGE = 'ghcr.io/mrhydesevilbrother/tandoor-bring-sync';
const PACKAGE_OWNER = 'MrHydesEvilBrother';
const PACKAGE_NAME = 'tandoor-bring-sync';
const REPOSITORY = `${PACKAGE_OWNER}/${PACKAGE_NAME}`;
// Both legacy objects existed before the clean repository could be initialized.
const MIGRATION_BOUNDARY = Date.parse('2026-11-30T07:36:35Z');
const SHA = /^[a-f0-9]{40}$/;
const VERSION = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-beta\.(0|[1-9]\d*))?$/;
function version(value) {
  if (!VERSION.test(value) || value.length > 80) throw new Error('Unsupported version');
  return value;
}
function metadataLookupError(resource, error) {
  const status = error?.status;
  const detail = Number.isInteger(status) && status >= 400 && status <= 599 ? ` (HTTP ${status})` : '';
  return new Error(`Could not read ${resource} metadata${detail}`);
}
function configuredId(value, name) {
  const id = Number(value);
  if (typeof value !== 'string' || !/^[1-9]\d*$/.test(value) || !Number.isSafeInteger(id)) {
    throw new Error(`Configure the independently verified ${name} ID`);
  }
  return id;
}
async function checkPackage(github, repo, {visibility, repositoryId, packageId}) {
  if (!['private', 'public'].includes(visibility) ||
      !Number.isSafeInteger(repositoryId) || repositoryId <= 0 ||
      !Number.isSafeInteger(packageId) || packageId <= 0) {
    throw new Error('Invalid publication identity');
  }
  const {data: repository} = await github.rest.repos.get(repo).catch(error => {
    throw metadataLookupError('repository', error);
  });
  const repositoryCreated = Date.parse(repository?.created_at);
  if (repository?.full_name !== REPOSITORY || repository.id !== repositoryId ||
      repository.private !== (visibility === 'private') || repository.visibility !== visibility ||
      typeof repository.created_at !== 'string' || !(repositoryCreated > MIGRATION_BOUNDARY)) {
    throw new Error('Repository identity, creation date or visibility is not authorized');
  }

  let pkg;
  try {
    ({data: pkg} = await github.rest.packages.getPackageForUser({username:PACKAGE_OWNER,
      package_type:'container', package_name:PACKAGE_NAME}));
  } catch (error) {
    if (error?.status === 404) return 'absent';
    throw metadataLookupError('GHCR package', error);
  }
  if (pkg?.visibility !== visibility) {
    throw new Error('GHCR package visibility does not match the explicit authorization');
  }
  if (pkg.id !== packageId || pkg.name !== PACKAGE_NAME || pkg.package_type !== 'container' ||
      typeof pkg.owner?.login !== 'string' || pkg.owner.login.toLowerCase() !== PACKAGE_OWNER.toLowerCase() ||
      typeof pkg.created_at !== 'string' || !(Date.parse(pkg.created_at) >= repositoryCreated)) {
    throw new Error('GHCR package identity or creation date is not authorized');
  }
  const linked = pkg.repository;
  if ((linked?.id != null && linked.id !== repositoryId) ||
      (linked?.full_name && linked.full_name !== REPOSITORY)) {
    throw new Error('GHCR package repository association does not match the authorized repository');
  }
  return linked?.id === repositoryId && linked.full_name === REPOSITORY ? 'verified' : 'association-unavailable';
}
function packageMetadataIssue(state) {
  return state === 'absent' ? 'GHCR package metadata is unavailable (HTTP 404)' :
    'GHCR package repository association requires both the target repository ID and full name';
}
async function verifyPackage(github, repo, identity, wait = sleep) {
  const attempts = 6;
  for (let attempt = 1; attempt <= attempts; attempt++) {
    const state = await checkPackage(github, repo, identity);
    if (state === 'verified') return;
    if (attempt === attempts) throw new Error(`${packageMetadataIssue(state)} after ${attempts} attempts`);
    await wait(1000 * attempt);
  }
}
module.exports = async ({github, context, inputs, gates}) => {
  if (context.eventName !== 'workflow_dispatch' || context.ref !== 'refs/heads/main' ||
      `${context.repo.owner}/${context.repo.repo}` !== REPOSITORY || !SHA.test(context.sha)) {
    throw new Error('Image publication requires a manual dispatch of reviewed main');
  }
  const visibility = inputs.visibility || 'private';
  if (!['private','public'].includes(visibility) || (visibility === 'public' &&
      (inputs.mode !== 'release' || gates.publicRelease !== 'true'))) {
    throw new Error('Public distribution is disabled without its separate release approval');
  }
  const repositoryId = configuredId(gates.repositoryId, 'target repository');
  const packageId = configuredId(gates.packageId, 'target GHCR package');
  if (inputs.verified_package_id !== String(packageId)) {
    throw new Error('Confirm the independently verified target GHCR package ID');
  }
  if (context.payload?.repository?.id !== repositoryId) {
    throw new Error('Dispatch repository ID does not match the configured target');
  }
  const repo = context.repo;
  const {data: main} = await github.rest.git.getRef({...repo,ref:'heads/main'});
  if (main.object.sha !== context.sha) throw new Error('Publication policy is stale; dispatch current main');
  const {data: actor} = await github.rest.repos.getCollaboratorPermissionLevel({...repo,username:context.actor});
  if (!['admin','maintain','write'].includes(actor.permission)) throw new Error('Publication requires a repository writer');
  const sha = inputs.sha;
  if (!SHA.test(sha || '')) throw new Error('A full exact source SHA is required');
  const {data: comparison} = await github.rest.repos.compareCommits({...repo,base:sha,head:main.object.sha});
  if (!['identical','ahead'].includes(comparison.status)) throw new Error('Source must be a reviewed main ancestor');
  const runs = await github.paginate(github.rest.actions.listWorkflowRuns, {...repo,
    workflow_id:'ci.yaml',head_sha:sha,event:'push',branch:'main',per_page:100});
  if (!runs.some(r => r.head_sha === sha && r.head_branch === 'main' && r.event === 'push' &&
      r.status === 'completed' && r.conclusion === 'success')) throw new Error('Exact main source CI must succeed first');
  const read = async path => {
    const {data: file} = await github.rest.repos.getContent({...repo,path,ref:sha});
    if (file.type !== 'file' || file.encoding !== 'base64' || file.size > 1024 * 1024) throw new Error('Invalid source metadata');
    return Buffer.from(file.content, 'base64').toString('utf8');
  };
  const v = version((await read('selfservice/VERSION')).trim());
  const manifest = JSON.parse(await read('.release-please-manifest.json'));
  if (manifest['.'] !== v || !(await read('Dockerfile')).includes(`org.opencontainers.image.version="${v}"`)) {
    throw new Error('Source version, release manifest and OCI version must agree');
  }
  let tag, channel = '';
  if (inputs.mode === 'private-test') {
    if (gates.privateTest !== 'true' || inputs.authorization !== 'publish-private-test' ||
        inputs.release_tag || inputs.create_alias === true || inputs.create_alias === 'true') {
      throw new Error('Private-test gate/authorization required; no release tags or aliases');
    }
    tag = `dev-${sha}`;
  } else if (inputs.mode === 'release') {
    if (gates.release !== 'true' || inputs.authorization !== (visibility === 'private' ? 'publish-private-release' : 'publish-public-release') || inputs.release_tag !== `v${v}`) {
      throw new Error('Private release gate and exact release authorization required');
    }
    tag = inputs.release_tag;
    const {data: release} = await github.rest.repos.getReleaseByTag({...repo,tag});
    if (release.draft || release.tag_name !== tag || release.prerelease !== v.includes('-beta.') ||
        release.author?.id !== 41898282) throw new Error('Expected the published Release Please release');
    let {data: ref} = await github.rest.git.getRef({...repo,ref:`tags/${tag}`});
    for (let depth=0; ref.object.type === 'tag' && depth<5; depth++) {
      const {data: annotated} = await github.rest.git.getTag({...repo,tag_sha:ref.object.sha});
      ref = {object:annotated.object};
    }
    if (ref.object.type !== 'commit' || ref.object.sha !== sha) throw new Error('Release tag does not resolve to the exact source');
    const prs = await github.paginate(github.rest.repos.listPullRequestsAssociatedWithCommit, {...repo,commit_sha:sha,per_page:100});
    let reviewed = false;
    for (const associated of prs) {
      const {data: pr} = await github.rest.pulls.get({...repo,pull_number:associated.number});
      if (pr.merged_at && pr.merge_commit_sha === sha && pr.base.ref === 'main' &&
          pr.base.repo?.full_name === REPOSITORY && pr.base.repo.id === repositoryId &&
          pr.head.repo?.full_name === REPOSITORY && pr.head.repo.id === repositoryId &&
          pr.head.ref === 'release-please--branches--main' && pr.user?.id === 41898282 &&
          pr.labels.some(l => l.name === 'autorelease: tagged')) reviewed = true;
    }
    if (!reviewed) throw new Error('Release must come from a merged same-repository Release Please PR');
    channel = v.includes('-beta.') ? 'beta' : 'latest';
  } else throw new Error('Unsupported publication mode');
  // A scoped token may omit the repository object. This job can authorize
  // building only. The protected writer must verify the full link before login.
  const packageState = await checkPackage(github, repo, {visibility, repositoryId, packageId});
  if (packageState === 'absent') throw new Error(packageMetadataIssue(packageState));
  const {data: commit} = await github.rest.repos.getCommit({...repo,ref:sha});
  const epoch = Math.floor(Date.parse(commit.commit.committer.date) / 1000);
  if (!Number.isSafeInteger(epoch) || epoch <= 0) throw new Error('Invalid source timestamp');
  return {image:IMAGE,sha,version:v,tag,channel,epoch,repositoryId,packageId,visibility,environment:visibility === 'private' ? 'ghcr-private-publication' : 'ghcr-public-publication',
    createAlias:inputs.create_alias === true || inputs.create_alias === 'true'};
};
module.exports.verifyPackage = verifyPackage;
module.exports.version = version;
module.exports.IMAGE = IMAGE;
