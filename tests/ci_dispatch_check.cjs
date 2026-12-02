'use strict';
const assert = require('assert/strict');
const fs = require('fs');
const yaml = require('js-yaml');
const verify = require('../.github/scripts/verify-release-dispatch.cjs');
const dispatch = require('../.github/scripts/dispatch-release-ci.cjs');

(async () => {
  const sha = 'a'.repeat(40), branch = 'release-please--branches--main';
  const context = {eventName: 'workflow_dispatch', sha, ref: `refs/heads/${branch}`, repo: {owner:'synthetic', repo:'disposable'}};
  const original = {state:'open', number:42, user:{id:41898282,login:'github-actions[bot]',type:'Bot'}, base:{ref:'main',repo:{full_name:'synthetic/disposable'}}, head:{sha, ref:branch, repo:{full_name:'synthetic/disposable'}}, labels:[{name:'autorelease: pending'}]};
  const run = (pr = original, changes = {}) => verify({context, expectedSha:sha, prNumber:'42',
    github:{rest:{pulls:{get: async () => ({data:pr})}}}, ...changes});
  assert.match(await run(), /Validated release PR #42/);
  for (const change of [
    {expectedSha:'main'}, {expectedSha:'b'.repeat(40)}, {prNumber:'42; echo injected'},
    {context:{...context,eventName:'pull_request'}}, {context:{...context,ref:'refs/heads/main'}},
    {context:{...context,ref:'refs/heads/release-please--branches--main-extra'}},
  ]) await assert.rejects(run(original, change));
  for (const change of [
    {state:'closed'}, {base:{...original.base,ref:'other'}}, {base:{...original.base,repo:{full_name:'foreign/repository'}}}, {labels:[]},
    {user:{...original.user,id:123}}, {user:{...original.user,login:'other[bot]'}}, {user:{...original.user,type:'User'}},
    {head:{...original.head,sha:'b'.repeat(40)}},
    {head:{...original.head,repo:{full_name:'foreign/fork'}}},
    {head:{...original.head,repo:null}}, {head:{...original.head,ref:'unrelated'}},
  ]) await assert.rejects(run({...original,...change}));

  // Only metadata APIs are available to this privileged dispatcher. It never
  // loads files/commands from a release branch or runs its tests here.
  const mainContext={...context,eventName:'push',ref:'refs/heads/main',sha:'c'.repeat(40)};
  function fixture({prs=[original], current=original, runs=[], mainSha=mainContext.sha}={}) {
    const calls=[], queries=[];let reads=0;
    const github={rest:{pulls:{list:async args=>{queries.push(args);return {data:prs};},
      get:async()=>({data:++reads===1?original:current})},
      git:{getRef:async()=>({data:{object:{sha:mainSha}}})},
      repos:{getContent:async args=>{queries.push(args);return {data:{type:'file',sha:'d'.repeat(40)}};}},
      actions:{listWorkflowRuns:()=>{},createWorkflowDispatch:async args=>{calls.push(args);}}},
      paginate:async (_method,args)=>{queries.push(args);return runs;}};
    return {github,calls,queries,run:(changes={})=>dispatch({github,context:mainContext,...changes})};
  }
  const fresh=fixture();await fresh.run();
  assert.deepEqual(fresh.calls,[{...context.repo,workflow_id:'ci.yaml',ref:branch,
    inputs:{release_pr:'42',expected_sha:sha}}]);
  assert.equal(fresh.queries[0].base,'main');assert.equal(fresh.queries[0].head,'synthetic:'+branch);
  assert.equal(fresh.queries[1].head_sha,sha);assert.equal(fresh.queries[1].workflow_id,'ci.yaml');
  assert.match(await fixture({prs:[]}).run(),/No open release PR/);
  for(const runs of [
    [{head_sha:sha,head_branch:branch,event:'workflow_dispatch',status:'queued'}],
    [{head_sha:sha,head_branch:branch,event:'workflow_dispatch',status:'in_progress'}],
    [{head_sha:sha,head_branch:branch,event:'workflow_dispatch',status:'completed',conclusion:'success'}],
  ]) {const f=fixture({runs});await f.run();assert.equal(f.calls.length,0);}
  for(const run of [
    {head_sha:'b'.repeat(40)}, {head_branch:'unrelated'}, {event:'push'},
    {event:'pull_request',status:'completed',conclusion:'success'},
    {status:'completed',conclusion:'failure'}, {status:'completed',conclusion:'cancelled'},
  ]) {const f=fixture({runs:[{head_sha:sha,head_branch:branch,event:'workflow_dispatch',status:'queued',...run}]});
    await f.run();assert.equal(f.calls.length,1);}
  const retry=fixture();await retry.run();
  retry.github.paginate=async()=>[{head_sha:sha,head_branch:branch,event:'workflow_dispatch',status:'queued'}];
  await retry.run();assert.equal(retry.calls.length,1);
  for(const change of [
    {prs:[original,original]}, {mainSha:'d'.repeat(40)},
    {current:{...original,head:{...original.head,sha:'b'.repeat(40)}}},
    {current:{...original,state:'closed'}}, {current:{...original,labels:[]}},
    {current:{...original,head:{...original.head,repo:{full_name:'foreign/fork'}}}},
    {current:{...original,base:{...original.base,ref:'other'}}},
    {current:{...original,user:{id:1}}},
  ]) {const f=fixture(change);await assert.rejects(f.run());assert.equal(f.calls.length,0);}
  for(const badContext of [{...mainContext,ref:'refs/heads/'+branch},{...mainContext,eventName:'pull_request'}]) {
    const f=fixture();await assert.rejects(f.run({context:badContext}));assert.equal(f.calls.length,0);
  }
  for(const proposed of [{type:'file',sha:'e'.repeat(40)},{type:'symlink',sha:'d'.repeat(40)}]) {
    const f=fixture();f.github.rest.repos.getContent=async args=>({data:args.ref===sha?proposed:{type:'file',sha:'d'.repeat(40)}});
    await assert.rejects(f.run());assert.equal(f.calls.length,0);
  }
  assert.deepEqual(fresh.queries.filter(q=>q.path).map(q=>q.ref),[mainContext.sha,sha,mainContext.sha,sha]);
  const unsafe=fixture();unsafe.github.rest.pulls.get=async()=>({data:{...original,user:{id:1}}});
  await assert.rejects(unsafe.run());assert.equal(unsafe.calls.length,0);

  const ci = yaml.load(fs.readFileSync('.github/workflows/ci.yaml','utf8'));
  assert(ci.on.workflow_dispatch.inputs.expected_sha.required);
  assert(ci.on.workflow_dispatch.inputs.release_pr.required);
  assert.deepEqual(ci.permissions, {contents:'read','pull-requests':'read'});
  assert.equal(ci.jobs.validate.name, undefined); // Preserve existing required check "validate".
  const steps = ci.jobs.validate.steps;
  assert.equal(steps[0].with.ref, '${{ github.sha }}');
  assert.equal(steps[0].with['persist-credentials'], false);
  assert(steps[1].name.includes('Verify dispatched'));
  assert(steps.at(-1).name.includes('Recheck dispatched'));
  assert.equal(ci.on.pull_request_target, undefined);
  assert.deepEqual(Object.keys(ci.jobs),['validate','images']);
  assert.deepEqual(ci.jobs.images.permissions,{contents:'read'});
  assert.equal(ci.jobs.images.uses,'./.github/workflows/image-build.yaml');
  for(const guard of [steps[1],steps.at(-1)]) {
    assert.equal(guard.if,"github.event_name == 'workflow_dispatch'");
    assert.equal(guard.env.EXPECTED_SHA,'${{ inputs.expected_sha }}');
    assert.equal(guard.env.RELEASE_PR,'${{ inputs.release_pr }}');
    assert(guard.with.script.includes("require('./.github/scripts/verify-release-dispatch.cjs')"));
    assert(guard.with.script.includes('expectedSha: process.env.EXPECTED_SHA'));
  }
  assert(!JSON.stringify(ci).includes('secrets.'));
  const release = yaml.load(fs.readFileSync('.github/workflows/release.yaml','utf8'));
  assert.equal(release.jobs.release.steps[0].with['skip-github-release'],undefined);
  assert(!JSON.stringify(release).includes('RELEASE_PUBLISH_ENABLED'));
  assert.equal(release.on.pull_request_target,undefined);
  assert.deepEqual(release.on.push.branches,['main']);
  assert.equal(release.jobs.release.if,"github.ref == 'refs/heads/main'");
  assert.equal(release.jobs.release.steps.length,1);
  assert.deepEqual(release.jobs.release.permissions,{'contents':'write','pull-requests':'write'});
  const automatic=release.jobs['validate-release-pr'];
  assert.equal(automatic.steps.length,2);
  assert.equal(automatic.needs,'release');assert.equal(automatic.if,"github.ref == 'refs/heads/main'");
  assert.deepEqual(automatic.permissions,{contents:'read','pull-requests':'read',actions:'write'});
  assert.equal(automatic.steps[0].with.ref,'${{ github.sha }}');
  assert.equal(automatic.steps[0].with['persist-credentials'],false);
  assert(automatic.steps[1].with.script.includes("require('./.github/scripts/dispatch-release-ci.cjs')"));
  assert.equal(release.concurrency['cancel-in-progress'],false);
  assert(!JSON.stringify(automatic).includes('head.ref'));
  assert.equal(release.jobs.release.steps[0].uses,'googleapis/release-please-action@5c625bfb5d1ff62eadeeb3772007f7f66fdcf071');
  assert(steps.find(step => step.name === 'Validate release automation without publishing').run.includes('release-please@17.3.0'));
  console.log('PASS: automatic/manual exact-head dispatch, bot/repository/base/branch identity, stale/race rejection, deduplication and retries, read-only validate job, trusted-main dispatcher and automatic release wiring');
})().catch(error => {console.error(error);process.exit(1);});
