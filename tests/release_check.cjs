'use strict';
/* Real manifest/factory/versioning/release paths; only the GitHub transport is
 * disposable memory. Never inject newVersion or call real GitHub mutations. */
const assert = require('assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const {execFileSync} = require('child_process');
const {Manifest} = require('release-please/build/src/manifest');
const {Version} = require('release-please/build/src/version');
const {Generic} = require('release-please/build/src/updaters/generic');

const read = path => fs.readFileSync(path, 'utf8');
const sourceConfig = JSON.parse(read('release-please-config.json'));
const firstVersion = '0.2.0-beta.1';
const importMessage = 'fix: align release metadata for the clean repository\n\nRelease-As: ' + firstVersion;
const sha = digit => digit.repeat(40);
const silent = {debug(){}, info(){}, warn(){}, error(){}};

function transport() {
  const state = {files:new Map(['release-please-config.json','.release-please-manifest.json','selfservice/VERSION','Dockerfile','CHANGELOG.md'].map(path=>[path,read(path)])),
    commits:[{sha:sha('b'),message:importMessage,files:['selfservice/VERSION']}],
    releases:[], tags:[], open:[], merged:[], created:0, updated:0, published:0, releaseOptions:[]};
  if (JSON.parse(state.files.get('.release-please-manifest.json'))['.'] !== '0.0.0') {
    state.files.set('CHANGELOG.md', '# Changelog\n');
  }
  state.files.set('.release-please-manifest.json', JSON.stringify({'.':'0.0.0'}));
  state.files.set('selfservice/VERSION', firstVersion + '\n');
  state.files.set('Dockerfile', new Generic({version:Version.parse(firstVersion)}).updateContent(read('Dockerfile')));
  const github = {
    repository:{owner:'synthetic',repo:'disposable',defaultBranch:'main'},
    getFileJson:async path=>JSON.parse(state.files.get(path)),
    releaseIterator:async function*(){yield* state.releases;},
    tagIterator:async function*(){yield* state.tags;},
    mergeCommitIterator:async function*(){yield* state.commits;},
    pullRequestIterator:async function*(_branch,status){yield* (status==='OPEN'?state.open:status==='MERGED'?state.merged:[]);},
    createPullRequest:async (pr,_base,_message,updates)=>{
      state.created++;
      const files=new Map(state.files);
      for(const update of updates)files.set(update.path,update.updater.updateContent(files.get(update.path)));
      const created={...pr,number:42,headFiles:files};state.open.push(created);return created;
    },
    updatePullRequest:async ()=>{state.updated++;throw new Error('Identical reruns must not update the PR');},
    createRelease:async (release,options)=>{
      const tagName=release.tag.toString();
      assert(!state.tags.some(t=>t.name===tagName),'Duplicate tag publication attempted');
      state.published++;state.releaseOptions.push(options);
      state.tags.push({name:tagName,sha:release.sha});
      const published={tagName,name:release.name,sha:release.sha,notes:release.notes,url:'https://synthetic.invalid/'+tagName};
      state.releases.push(published);return published;
    },
    commentOnIssue:async()=>{},
    removeIssueLabels:async labels=>{state.merged.forEach(pr=>{pr.labels=pr.labels.filter(label=>!labels.includes(label));});},
    addIssueLabels:async labels=>{state.merged.forEach(pr=>{pr.labels.push(...labels);});},
  };
  return {state,github};
}
const load = github => Manifest.fromManifest(github,'main',undefined,undefined,{logger:silent});
const candidate = async github => {
  const candidates=await (await load(github)).buildPullRequests();assert.equal(candidates.length,1);return candidates[0];
};
const merge = (state,pr,mergeSha) => {
  state.files=new Map(pr.headFiles);
  state.open=[];
  const merged={...pr,sha:mergeSha};state.merged.push(merged);
  state.commits.unshift({sha:mergeSha,message:pr.title,files:['selfservice/VERSION'],pullRequest:merged});
  return merged;
};
function consistentFiles(pr,version) {
  assert.equal(pr.headFiles.get('selfservice/VERSION').trim(),version);
  assert.equal(JSON.parse(pr.headFiles.get('.release-please-manifest.json'))['.'],version);
  assert(pr.headFiles.get('Dockerfile').includes(`org.opencontainers.image.version="${version}"`));
  assert(pr.headFiles.get('CHANGELOG.md').includes(version));
}

(async()=>{
  const tracked = JSON.parse(read('.release-please-manifest.json'))['.'];
  const version = read('selfservice/VERSION').trim();
  assert.equal(tracked === '0.0.0' ? firstVersion : tracked, version);
  assert(read('Dockerfile').includes(`org.opencontainers.image.version="${version}"`));
  assert.equal(sourceConfig['bootstrap-sha'], undefined);
  assert.equal(sourceConfig['last-release-sha'], undefined);
  assert.equal(sourceConfig.packages['.']['release-as'], undefined);

  const wrongSeed = transport();
  wrongSeed.state.files.set('.release-please-manifest.json', JSON.stringify({'.':firstVersion}));
  assert((await candidate(wrongSeed.github)).body.toString().includes(`compare/v${firstVersion}...v${firstVersion}`));

  const nonConventional = transport();
  nonConventional.state.commits[0].message = 'Import source';
  assert.deepEqual(await (await load(nonConventional.github)).buildPullRequests(), []);

  const missingOverride = transport();
  missingOverride.state.commits[0].message = importMessage.split('\n')[0];
  assert.notEqual((await candidate(missingOverride.github)).version.toString(), firstVersion);

  const {state,github}=transport();
  assert.equal(JSON.parse(state.files.get('.release-please-manifest.json'))['.'],'0.0.0');
  const first=await candidate(github);
  assert.equal(first.version.toString(),'0.2.0-beta.1');
  assert.equal(first.headRefName,'release-please--branches--main');
  assert(!first.body.toString().includes('compare/v0.2.0-beta.1...v0.2.0-beta.1'));
  assert(first.body.toString().includes('align release metadata for the clean repository'));
  await (await load(github)).createPullRequests();
  assert.equal(state.created,1);consistentFiles(state.open[0],firstVersion);
  if (tracked === '0.0.0') {
    assert(state.open[0].headFiles.get('CHANGELOG.md').includes('## Upgrade notes for the initial beta'));
  }
  // Ordinary development merges run release creation too, but an unmerged
  // release PR cannot publish anything.
  await (await load(github)).createReleases();
  assert.equal(state.published,0);assert.deepEqual(state.tags,[]);
  // Repeated execution keeps the same release PR, body and commit.
  await (await load(github)).createPullRequests();
  assert.equal(state.created,1);assert.equal(state.updated,0);assert.equal(state.published,0);
  const merged=merge(state,state.open[0],sha('c'));
  const rootCommit = state.commits.at(-1);
  const releases=await (await load(github)).buildReleases();assert.equal(releases.length,1);
  assert.equal(releases[0].tag.toString(),'v0.2.0-beta.1');
  assert.equal(releases[0].name,'v0.2.0-beta.1');assert.equal(releases[0].prerelease,true);
  assert.equal(releases[0].sha,merged.sha);
  // The normal action publishes the merged release PR automatically. Before
  // publication its pending label still prevents another release PR.
  await (await load(github)).createPullRequests();assert.equal(state.created,1);
  assert.equal(state.published,0);assert.equal(state.tags.length,0);
  // All mutations below are only against the disposable in-memory transport.
  await (await load(github)).createReleases();
  assert.equal(state.published,1);assert.equal(state.releaseOptions[0].prerelease,true);
  await (await load(github)).createReleases();assert.equal(state.published,1);
  assert.equal(state.tags[0].name,'v0.2.0-beta.1');

  // The first release cuts off the root commit footer. No config edit is
  // necessary for the next conventional commit to advance the real release.
  assert.equal(state.files.get('release-please-config.json'), read('release-please-config.json'));
  for(const message of ['fix: correction','feat: addition','feat!: incompatible beta change']) {
    state.commits=[{sha:sha('d'),message,files:['selfservice/VERSION']},
      {sha:merged.sha,message:merged.title,files:['selfservice/VERSION'],pullRequest:merged},
      rootCommit];
    const second=await candidate(github);assert.equal(second.version.toString(),'0.2.0-beta.2',message);
  }
  await (await load(github)).createPullRequests();assert.equal(state.created,2);
  consistentFiles(state.open[0],'0.2.0-beta.2');
  await (await load(github)).createPullRequests();assert.equal(state.created,2);assert.equal(state.updated,0);
  merge(state,state.open[0],sha('e'));
  const secondRelease=await (await load(github)).buildReleases();assert.equal(secondRelease.length,1);
  assert.equal(secondRelease[0].tag.toString(),'v0.2.0-beta.2');assert.equal(secondRelease[0].name,'v0.2.0-beta.2');
  assert.equal(secondRelease[0].prerelease,true);
  await (await load(github)).createReleases();await (await load(github)).createReleases();
  assert.equal(state.published,2);assert.deepEqual(state.tags.map(t=>t.name),['v0.2.0-beta.1','v0.2.0-beta.2']);
  state.commits.unshift({sha:sha('f'),message:'chore: update GHCR publication and docs',files:['.github/workflows/images.yaml']});
  assert.deepEqual(await (await load(github)).buildPullRequests(), []);
  state.commits.shift();
  // The currently published beta.2 advances to beta.3, without publishing
  // that open candidate when an ordinary development merge runs the action.
  state.commits.unshift({sha:sha('f'),message:'feat: next beta feature',files:['selfservice/VERSION']});
  const third=await candidate(github);assert.equal(third.version.toString(),'0.2.0-beta.3');
  await (await load(github)).createPullRequests();consistentFiles(state.open[0],'0.2.0-beta.3');
  await (await load(github)).createReleases();assert.equal(state.published,2);
  // Check CI against the first generated release PR and the next release PR.
  if (!process.env.RELEASE_FIXTURE_CHILD) {
    const directory = fs.mkdtempSync(path.join(os.tmpdir(),'bridge-release-regression-'));
    try {
      fs.mkdirSync(path.join(directory,'selfservice'));
      for (const files of [merged.headFiles, state.files]) {
        for (const [file, content] of files) fs.writeFileSync(path.join(directory,file), content);
        execFileSync(process.execPath,[__filename],{
          cwd:directory,env:{...process.env,RELEASE_FIXTURE_CHILD:'1'},stdio:'pipe',
        });
      }
    } finally { fs.rmSync(directory,{recursive:true,force:true}); }
  }
  console.log('PASS: real release-please manifest/factory bootstrap, beta progression for fix/feat/breaking, PR/version/OCI/manifest consistency, exact release names/tags, automatic publication of merged release PRs and idempotent PR/releases (memory-only GitHub)');
})().catch(error=>{console.error(error);process.exit(1);});
