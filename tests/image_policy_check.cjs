'use strict';
const assert = require('assert/strict');
const fs = require('fs');
const yaml = require('js-yaml');
const policy = require('../.github/scripts/image-policy.cjs');
const repo = {owner:'MrHydesEvilBrother',repo:'tandoor-bring-sync'};
const repository = `${repo.owner}/${repo.repo}`, sha='a'.repeat(40);
const repositoryId = 1234;
const packageId = 5678;
const repositoryCreated = '2026-12-01T00:00:00Z';
const packageCreated = '2026-12-01T02:00:00Z';
const repositoryLink = {id: repositoryId, full_name: repository};
const privatePackage = {id: packageId, owner: {login: repo.owner}, name: repo.repo,
  package_type: 'container', visibility: 'private', created_at: packageCreated, repository: repositoryLink};
const packageRequest = {username: repo.owner, package_type: 'container', package_name: repo.repo};
function fixture(changes={}) {
  const state={private:true,package:'private',permission:'write',status:'ahead',ci:true,
    main:sha,tag:sha,version:'0.2.0-beta.1',draft:false,prerelease:true,merged:true,bot:41898282,
    repoCreated:repositoryCreated,
    ...changes};
  const context={repo,eventName:'workflow_dispatch',ref:'refs/heads/main',sha,actor:'synthetic-owner',payload:{repository:{id:repositoryId}}};
  const inputs={mode:'private-test',sha,release_tag:'',authorization:'publish-private-test',
    verified_package_id: String(packageId)};
  const gates={privateTest:'true',release:'true',packageId:String(packageId),repositoryId:String(repositoryId)};
  const github={rest:{
    repos:{get:async()=>({data:{...repositoryLink,private:state.private,visibility:state.private?'private':'public',created_at:state.repoCreated}}),
      getCollaboratorPermissionLevel:async()=>({data:{permission:state.permission}}),
      compareCommits:async()=>({data:{status:state.status}}),
      getContent:async({path,ref})=>{
        assert.equal(ref,sha);
        const text=path==='selfservice/VERSION'?state.version:path==='.release-please-manifest.json'?
          JSON.stringify({'.':state.manifestVersion ?? state.version}):`LABEL org.opencontainers.image.version="${state.version}"`;
        return {data:{type:'file',encoding:'base64',size:text.length,content:Buffer.from(text).toString('base64')}};
      },getCommit:async()=>({data:{commit:{committer:{date:'2026-11-15T18:00:00Z'}}}}),
      getReleaseByTag:async({tag})=>({data:{tag_name:tag,draft:state.draft,prerelease:state.prerelease,author:{id:state.bot}}}),
      listPullRequestsAssociatedWithCommit:()=>{}},
    git:{getRef:async({ref})=>({data:{object:{type:'commit',sha:ref==='heads/main'?state.main:state.tag}}})},
    actions:{listWorkflowRuns:()=>{}},
    pulls:{get:async()=>({data:{merged_at:state.merged?'2026-11-15':null,merge_commit_sha:sha,
      base:{ref:'main',repo:repositoryLink},head:{ref:'release-please--branches--main',repo:repositoryLink},
      user:{id:state.bot},labels:[{name:'autorelease: tagged'}]}})},
    packages:{getPackageForUser:async params=>{
      assert.deepEqual(params, packageRequest);
      if (state.package==='absent')throw Object.assign(new Error('absent'),{status:404});
      if (state.package==='denied')throw Object.assign(new Error('denied'),{status:403});
      return {data:{...privatePackage,visibility:state.package,repository:{id:repositoryId,full_name:repository}}};
    }}},
    paginate:async(method)=>method===github.rest.actions.listWorkflowRuns?
      (state.ci?[{head_sha:sha,head_branch:'main',event:'push',status:'completed',conclusion:'success'}]:[]):[{number:7}]};
  return {context,inputs,gates,github,state,run:async function(extra={}){return policy({context,inputs,gates,github,...extra});}};
}
function packageResponses(...responses) {
  const f = fixture({private: responses.at(-1)?.visibility !== 'public'});
  let calls = 0;
  const waits = [];
  f.github.rest.packages.getPackageForUser = async params => {
    assert.deepEqual(params, packageRequest);
    const response = responses[Math.min(calls++, responses.length - 1)];
    if (typeof response === 'number') {
      throw Object.assign(new Error('synthetic sensitive API details'), {status: response});
    }
    return {data: response};
  };
  return {...f, waits, get calls() { return calls; },
    verify: (visibility, overrides = {}) => policy.verifyPackage(f.github, repo,
      {visibility, repositoryId, packageId, ...overrides}, async ms => { waits.push(ms); })};
}
(async()=>{
  const f=fixture(), initial=await f.run();
  assert.equal(initial.tag,'dev-'+sha);assert.equal(initial.image,policy.IMAGE);
  assert.equal(initial.packageId, packageId);
  for(const change of [{eventName:'push'},{eventName:'pull_request'},{eventName:'release'},
      {ref:'refs/heads/feature'},{repo:{owner:'foreign',repo:'fork'}}]) {
    await assert.rejects(f.run({context:{...f.context,...change}}));
  }
  for(const changes of [{private:false},{package:'public'},{package:'internal'},{package:'denied'},
      {permission:'read'},{status:'behind'},{status:'diverged'},{ci:false},{main:'b'.repeat(40)}]) await assert.rejects(fixture(changes).run());
  for(const privateTest of [undefined, 'false', 'TRUE']) {
    await assert.rejects(f.run({gates: {...f.gates, privateTest}}), /Private-test gate\/authorization required/);
  }
  for(const inputs of [{sha:'main'},{sha:'abc; bad'},{authorization:''},{release_tag:'v0.2.0-beta.1'},
      {mode:'public'}]) await assert.rejects(f.run({inputs:{...f.inputs,...inputs}}));
  for (const badId of [undefined, '', '0', packageId, '01', ' 42', '9007199254740992']) {
    await assert.rejects(f.run({gates:{...f.gates,packageId:badId}}), /verified target GHCR package ID/);
    await assert.rejects(f.run({gates:{...f.gates,repositoryId:badId}}), /verified target repository ID/);
  }
  for (const id of [undefined, '', String(packageId + 1), packageId, `0${packageId}`, `${packageId} `]) {
    await assert.rejects(f.run({inputs:{...f.inputs,verified_package_id:id}}), /Confirm.*target GHCR package ID/);
  }
  await assert.rejects(f.run({gates:{...f.gates,repositoryId:'1235'}}), /Dispatch repository ID/);
  await assert.rejects(fixture({manifestVersion:'0.0.0'}).run(), /Source version, release manifest and OCI version must agree/);
  await assert.rejects(fixture({repoCreated:'2026-11-10T00:00:00Z'}).run(), /Repository identity, creation date/);
  const release=fixture({package:'private'});
  release.inputs={...release.inputs,mode:'release',authorization:'publish-private-release',release_tag:'v0.2.0-beta.1'};
  // run's lexical inputs are intentionally replaced explicitly below.
  const runRelease=(target=release)=>policy({github:target.github,context:target.context,inputs:release.inputs,gates:target.gates});
  assert.equal((await runRelease()).visibility,'private');
  await assert.rejects(runRelease({...release,gates:{...release.gates, release: undefined}}), /Private release gate/);
  for(const changes of [{tag:'b'.repeat(40)},{draft:true},{prerelease:false},{merged:false},{bot:123},
      {package:'public'},{private:false},{ci:false}]) await assert.rejects(runRelease(fixture(changes)));
  const publicInputs={...release.inputs,visibility:'public',authorization:'publish-public-release'};
  const publicRelease=fixture({package:'public',private:false});
  const publicGates={...publicRelease.gates,publicRelease:'true'};
  await assert.rejects(policy({...publicRelease,inputs:publicInputs}), /separate release approval/);
  const publicPlan=await policy({...publicRelease,inputs:publicInputs,gates:publicGates});
  assert.equal(publicPlan.visibility,'public');
  assert.equal(publicPlan.tag,'v0.2.0-beta.1');
  assert.equal(publicPlan.environment,'ghcr-public-publication');
  assert.equal(publicPlan.packageId,packageId);
  assert.equal(publicPlan.repositoryId,repositoryId);
  await assert.rejects(policy({...publicRelease,inputs:{...publicInputs,verified_package_id:''},gates:publicGates}));
  await assert.rejects(policy({...release,inputs:publicInputs,gates:publicGates}), /Repository identity, creation date or visibility/);
  await assert.rejects(policy({...fixture({package:'absent',private:false}),inputs:publicInputs,gates:publicGates}), /HTTP 404/);
  await assert.rejects(policy({...publicRelease,inputs:{...publicInputs,mode:'private-test'},gates:publicGates}));
  const stable=fixture({version:'1.0.0',prerelease:false,package:'public',private:false});
  const stablePlan=await policy({...stable,inputs:{...publicInputs,release_tag:'v1.0.0'},gates:publicGates});
  assert.equal(stablePlan.visibility,'public');
  assert.equal(stablePlan.tag,'v1.0.0');
  for(const v of ['v1.0.0','1.0.0-rc.1','1.0.0+meta','01.0.0','1.0.0-beta.01']) assert.throws(()=>policy.version(v));

  const missingAssociation = 'GHCR package repository association requires both the target repository ID and full name';
  const wrongAssociation = 'GHCR package repository association does not match the authorized repository';
  const wrongIdentity = 'GHCR package identity or creation date is not authorized';
  const incomplete = [undefined, null, {}, {id:repositoryId}, {full_name:repository}];
  for (const visibility of ['private','public']) {
    const linked = {...privatePackage,visibility};
    const run = target => visibility === 'private' ? target.run() :
      policy({...target,inputs:publicInputs,gates:publicGates});
    for (const repository of incomplete) {
      const target = packageResponses({...linked,repository});
      assert.equal((await run(target)).packageId,packageId);
      await assert.rejects(target.verify(visibility), {message:`${missingAssociation} after 6 attempts`});
      assert.deepEqual(target.waits,[1000,2000,3000,4000,5000]);
    }
    const delayed=packageResponses(404,{...linked,repository:{}},linked);
    await delayed.verify(visibility);
    assert.equal(delayed.calls,3);
    assert.deepEqual(delayed.waits,[1000,2000]);
    for (const [response,message] of [
      [{...linked,visibility:'internal'}, 'GHCR package visibility does not match the explicit authorization'],
      [{...linked,id:packageId+1},wrongIdentity],
      [{...linked,id:String(packageId)},wrongIdentity],
      [{...linked,owner:undefined},wrongIdentity],
      [{...linked,owner:{login:'foreign'}},wrongIdentity],
      [{...linked,name:'other'},wrongIdentity],
      [{...linked,package_type:'docker'},wrongIdentity],
      // The configured IDs and link can all match; an old package is still forbidden.
      [{...linked,created_at:'2026-11-22T00:00:00Z'},wrongIdentity],
      [{...linked,created_at:undefined},wrongIdentity],
      [{...linked,repository:{id:repositoryId+1}},wrongAssociation],
      [{...linked,repository:{id:repositoryId,full_name:'foreign/other'}},wrongAssociation],
      [401,'Could not read GHCR package metadata (HTTP 401)'],
      [403,'Could not read GHCR package metadata (HTTP 403)'],
      [500,'Could not read GHCR package metadata (HTTP 500)'],
    ]) {
      const rejected = packageResponses(response,linked);
      await assert.rejects(rejected.verify(visibility),{message});
      const preflight = packageResponses(response,linked);
      await assert.rejects(run(preflight),new RegExp(message.split(' (HTTP')[0]));
      assert.equal(rejected.calls,1);
      assert.deepEqual(rejected.waits,[]);
    }
    await assert.rejects(packageResponses(linked).verify(visibility,{packageId:null}), /Invalid publication identity/);
    await assert.rejects(packageResponses(linked).verify(visibility,{repositoryId:null}), /Invalid publication identity/);
    const unavailable = packageResponses(404);
    unavailable.github.rest.repos.get = fixture({private:visibility==='private'}).github.rest.repos.get;
    await assert.rejects(run(unavailable), /HTTP 404/);
    await assert.rejects(unavailable.verify(visibility), /HTTP 404.*after 6 attempts/);
  }

  const workflow=yaml.load(fs.readFileSync('.github/workflows/images.yaml','utf8'));
  assert.deepEqual(Object.keys(workflow.on),['workflow_dispatch']);
  assert.equal(workflow.permissions.contents,'read');
  assert.equal(workflow.concurrency['cancel-in-progress'],false);
  assert.equal(workflow.jobs.authorize.permissions.packages,'read');
  assert.equal(workflow.jobs.publish.permissions.packages,'write');
  const distribution = workflow.jobs.distribution;
  assert.deepEqual(distribution.needs, ['authorize', 'build']);
  assert.equal(distribution.uses, './.github/workflows/container-distribution.yaml');
  assert.deepEqual(distribution.permissions, {contents:'read',actions:'read'});
  assert.deepEqual(distribution.with, {
    revision:'${{ fromJSON(needs.authorize.outputs.plan).sha }}',
    version:'${{ fromJSON(needs.authorize.outputs.plan).version }}',
    exact_beta1:"${{ fromJSON(needs.authorize.outputs.plan).version == '0.2.0-beta.1' }}"
  });
  assert.equal(distribution.if.replace(/\s+/g, ' '),
    "${{ !cancelled() && inputs.mode == 'release' && needs.authorize.result == 'success' && " +
    "(needs.build.result == 'success' || (needs.build.result == 'skipped' && " +
    "fromJSON(needs.authorize.outputs.plan).version == '0.2.0-beta.1')) }}");
  assert.deepEqual(workflow.jobs.publish.needs, ['authorize', 'build', 'distribution']);
  assert.equal(workflow.jobs.publish.if.replace(/\s+/g, ' '),
    "${{ !cancelled() && needs.authorize.result == 'success' && " +
    "((inputs.mode == 'release' && needs.distribution.result == 'success') || " +
    "(inputs.mode == 'private-test' && needs.build.result == 'success')) }}");
  assert.equal(workflow.jobs.publish.environment,'${{ fromJSON(needs.authorize.outputs.plan).environment }}');
  assert.equal(initial.environment,'ghcr-private-publication');
  assert.equal(initial.visibility,'private');
  assert.equal(workflow.on.workflow_dispatch.inputs.visibility.default,'private');
  assert.equal(workflow.on.workflow_dispatch.inputs.create_alias, undefined);
  assert.equal(workflow.on.workflow_dispatch.inputs.verified_package_id.type, 'string');
  assert.equal(workflow.on.workflow_dispatch.inputs.verified_package_id.default, undefined);
  assert(workflow.jobs.publish.steps.some(s=>s.name==='Revalidate authorization after build and environment approval'));
  assert.equal(workflow.on.workflow_dispatch.inputs.verified_package_id.required, true);
  const publishSteps = workflow.jobs.publish.steps;
  const verification = publishSteps.filter(s=>s.with?.script?.includes('await verifyPackage(github, context.repo, plan)'));
  assert.equal(verification.length,2);
  assert(verification[0].with.script.includes('process.env.APPROVED_IDENTITY'));
  assert.equal(verification[0].env.APPROVED_IDENTITY, '${{ secrets.GHCR_APPROVED_IDENTITY }}');
  const AsyncFunction = Object.getPrototypeOf(async function(){}).constructor;
  const checkApprovedIdentity = new AsyncFunction('github','context','require','process',verification[0].with.script);
  const verified = packageResponses(privatePackage);
  const environment = {PLAN:JSON.stringify(initial)};
  const importPolicy = path=>{
    assert.equal(path,'./.github/scripts/image-policy.cjs');
    return policy;
  };
  for (const identity of [undefined,'','1234:5679','1235:5678']) {
    await assert.rejects(checkApprovedIdentity(verified.github,verified.context,importPolicy,
      {env:{...environment,APPROVED_IDENTITY:identity}}), /Protected environment has not approved/);
  }
  assert.equal(verified.calls,0);
  await checkApprovedIdentity(verified.github,verified.context,importPolicy,
    {env:{...environment,APPROVED_IDENTITY:`${repositoryId}:${packageId}`}});
  assert.equal(verified.calls,1);
  const writer = publishSteps.findIndex(s=>s.env?.GHCR_TOKEN);
  assert(publishSteps.indexOf(verification[0]) < writer && writer < publishSteps.indexOf(verification[1]));
  const sourceGate = publishSteps.find(step => step.name === 'Verify the public release offers the matching source assets');
  assert.equal(sourceGate.if, "fromJSON(needs.authorize.outputs.plan).visibility == 'public'");
  const publishStep = publishSteps[writer];
  assert(publishStep.run.includes("visibility=p['visibility']"));
  assert(publishStep.run.includes("registry.login(os.environ['GITHUB_ACTOR'], os.environ.pop('GHCR_TOKEN'))"));
  assert.equal(publishStep.env.DOCKER_CONFIG, '${{ runner.temp }}/ghcr-docker-config');
  const cleanup = publishSteps.find(step => step.name === 'Remove registry credentials');
  assert.equal(cleanup.if, 'always()');
  assert(cleanup.run.includes('$RUNNER_TEMP/ghcr-docker-config/config.json'));
  assert(publishSteps.indexOf(verification[0]) < publishSteps.indexOf(sourceGate) && publishSteps.indexOf(sourceGate) < writer);
  const checkPublicSources = new AsyncFunction('github','context','require','process',sourceGate.with.script);
  const expectedAsset = {name:'corresponding-source.tar',size:1024,sha256:'sha256:'+'1'.repeat(64)};
  const asset = {name:expectedAsset.name,size:expectedAsset.size,state:'uploaded',digest:expectedAsset.sha256};
  const receipt = {tag:publicPlan.tag,revision:publicPlan.sha,source_assets:[expectedAsset]};
  const listReleaseAssets = () => {};
  const checkSources = (assets, verifiedReceipt = receipt) => checkPublicSources({
    rest:{repos:{
      getReleaseByTag:async params => {
        assert.deepEqual(params, {...repo,tag:publicPlan.tag});
        return {data:{id:42}};
      },
      listReleaseAssets
    }},
    paginate:async (method,params) => {
      assert.equal(method, listReleaseAssets);
      assert.deepEqual(params, {...repo,release_id:42,per_page:100});
      return assets;
    }
  }, {repo}, module => {
    assert.equal(module, 'node:fs');
    return {readFileSync:path => {
      assert.equal(path, 'distribution/container-distribution.json');
      return JSON.stringify(verifiedReceipt);
    }};
  }, {env:{PLAN:JSON.stringify(publicPlan)}});
  await checkSources([asset]);
  for (const assets of [[], [{...asset,name:'another.tar'}], [{...asset,size:2048}],
      [{...asset,digest:'sha256:'+'2'.repeat(64)}], [{...asset,state:'new'}]]) {
    await assert.rejects(checkSources(assets), /Upload the matching release asset before approval/);
  }
  for (const fields of [{tag:'v0.2.0-beta.2'}, {revision:'b'.repeat(40)}, {source_assets:[]}]) {
    await assert.rejects(checkSources([asset], {...receipt,...fields}), /Invalid corresponding-source receipt/);
  }
  for (const step of verification) {
    assert.equal(step.with['github-token'], '${{ secrets.GHCR_METADATA_READ_TOKEN || github.token }}');
  }
  const authorizeStep = workflow.jobs.authorize.steps.find(s=>s.id==='policy');
  const revalidateStep = publishSteps.find(s=>s.env?.EXPECTED_PLAN);
  for (const step of [authorizeStep,revalidateStep]) {
    assert.equal(step.env.TARGET_PACKAGE_ID, '${{ vars.GHCR_TARGET_PACKAGE_ID }}');
    assert.equal(step.env.TARGET_REPOSITORY_ID, '${{ vars.GHCR_TARGET_REPOSITORY_ID }}');
  }
  const ci=yaml.load(fs.readFileSync('.github/workflows/ci.yaml','utf8'));
  assert(!JSON.stringify(ci).includes('packages":"write'));
  const buildPath='./.github/workflows/image-build.yaml';
  const callers=fs.readdirSync('.github/workflows').filter(name=>/\.ya?ml$/.test(name)).sort().flatMap(name=>{
    const candidate=yaml.load(fs.readFileSync(`.github/workflows/${name}`,'utf8'));
    return Object.entries(candidate.jobs).filter(([,job])=>job.uses===buildPath).map(([job])=>`${name}:${job}`);
  });
  assert.deepEqual(callers,['ci.yaml:images','images.yaml:build']);
  assert.equal(ci.jobs.images.with.upload_image_artifact,undefined);
  assert.equal(workflow.jobs.build.needs,'authorize');
  assert.equal(workflow.jobs.build.if,
    "inputs.mode == 'private-test' || fromJSON(needs.authorize.outputs.plan).version != '0.2.0-beta.1'");
  assert.equal(workflow.jobs.build.with.source_sha,'${{ fromJSON(needs.authorize.outputs.plan).sha }}');
  assert.equal(workflow.jobs.build.with.upload_image_artifact,true);
  assert(!JSON.stringify(ci).includes('actions/upload-artifact'));
  const build=yaml.load(fs.readFileSync('.github/workflows/image-build.yaml','utf8'));
  assert.equal(build.on.workflow_call.inputs.upload_image_artifact.type,'boolean');
  assert.equal(build.on.workflow_call.inputs.upload_image_artifact.default,false);
  assert.deepEqual(build.jobs.image.strategy.matrix.include.map(x=>x.arch),['amd64','arm64']);
  assert(!JSON.stringify(build).includes('packages'));
  assert(!JSON.stringify(build).includes('push=true'));
  const steps=build.jobs.image.steps;
  const contents=steps.findIndex(s=>s.run?.includes('image_contents_check.py')&&s.run.includes('image_bundle.py'));
  const smoke=steps.findIndex(s=>s.run?.includes('docker_smoke.py')&&s.run.includes('compose_smoke.py'));
  const uploads=steps.filter(s=>s.uses?.startsWith('actions/upload-artifact@'));
  assert.equal(uploads.length,1);
  assert(contents>=0 && contents<smoke && smoke<steps.indexOf(uploads[0]));
  assert.equal(steps[contents].if,undefined);
  assert.equal(steps[smoke].if,undefined);
  const scan = steps.find(step=>step.name==='Scan the tested native image');
  assert.equal(scan.if,undefined);
  assert(steps.indexOf(scan)<steps.indexOf(uploads[0]));
  assert.equal(uploads[0].if,"inputs.upload_image_artifact && github.event_name == 'workflow_dispatch'");
  assert.equal(uploads[0].with.path,'${{ runner.temp }}/image.tar');
  assert.equal(uploads[0].with.name,'image-${{ matrix.arch }}');
  assert.equal(uploads[0].with['if-no-files-found'],'error');
  const publishDownloads = publishSteps.filter(step => step.uses?.startsWith('actions/download-artifact@'));
  assert.deepEqual(publishDownloads.map(step => [step.if, step.with]), [
    ["inputs.mode == 'private-test'", {pattern:'image-*',path:'artifacts'}],
    ["inputs.mode == 'release'", {name:'release-oci',path:'distribution'}]
  ]);
  assert(publishDownloads.every(step => publishSteps.indexOf(step) < writer));

  const prepare = yaml.load(fs.readFileSync('.github/workflows/container-distribution.yaml','utf8'));
  assert.deepEqual(prepare.permissions, {contents:'read',actions:'read'});
  assert.deepEqual(Object.keys(prepare.jobs), ['distribution']);
  assert.equal(prepare.jobs.distribution.permissions, undefined);
  const preparationSteps = prepare.jobs.distribution.steps;
  const assemble = preparationSteps.find(step => step.run?.includes('prepare_container_distribution.py'));
  assert(assemble.run.includes('cmp docs/container-beta.1-digests.json distribution/oci/container-distribution.json'));
  assert.equal(assemble.if, undefined);
  const distributionUploads = preparationSteps.filter(step => step.uses?.startsWith('actions/upload-artifact@'));
  assert.deepEqual(distributionUploads.map(step => [step.with.name,step.with.path]), [
    ['release-oci','distribution/oci/'], ['release-sources','distribution/sources/']
  ]);
  assert(distributionUploads.every(step => preparationSteps.indexOf(assemble) < preparationSteps.indexOf(step)));
  assert(!JSON.stringify(prepare).includes('packages'));
  assert(!JSON.stringify(prepare).includes('secrets.'));
  console.log('PASS: exact main/release provenance, GHCR gates, least privilege, native image tests, and verified distribution artifacts');
})().catch(error=>{console.error(error);process.exit(1);});
