import { assert, mockHost, mount, test } from 'orca/testing'
import * as panel from './panel'
const path='D:/example'
const api={id:'claude/aiping-claude',agent:'claude',label:'AI Ping · Claude Code',ready:true,source:'local',
  models:['GLM-5.4'],auth:'ANTHROPIC_AUTH_TOKEN',endpoint:'https://example.invalid',preset:'aiping-claude',nativeEngineer:true}
const profile=api.id
const project={path,bound:true,roles:{engineer:{model:api.models[0],profileId:profile,chatAgent:'pi',sessionId:'original',
  provider:api.label,agent:'claude',verified:true,surface:'chat',canApplyRoute:true}}}
const catalog={profiles:[api],project,roles:{engineer:{model:api.models[0],profile}},surface:'chat',
  effortModels:{'glm-5.4':['low','high','max'],'claude-fable-5-2':['low','medium','high','xhigh','max'],'gemini-4-carbon':['low','medium','high']}}
test('native chat hints, idle refresh and protocol-specific startup effort',async()=>{
 const calls=[]
 const host=mockHost({requests:{catalog:()=>catalog,'codex-models':()=>({models:[]}),
   submit:v=>{calls.push(v);return {id:'test'}},job:()=>({state:'done',result:{message:'ok'}}),
   'save-api':v=>{calls.push(v);return {...catalog,profile,message:'ok'}}}})
 const ui=await mount(panel,{host})
 try{
  await ui.press(ui.findAll({text:'配置'})[1])
  assert.ok(ui.find({text:'Pi 原生对话可调 · low / high / max'}))
  await ui.toggle(ui.findAll({type:'Collapsible'}).find(v=>v.props.title==='高级设置'))
  await ui.press({text:'刷新推理档位'})
  assert.deepEqual(calls.at(-1),{action:'refresh-efforts',payload:{project:path,role:'engineer',sessionId:'original'}})
  await ui.select({label:'SuperARIS 面板'},'api')
  await ui.press({text:'编辑配置'})
  assert.deepEqual(ui.find({label:'初始推理强度'}).props.options.map(v=>v.value),['default','low','high','max'])
  await ui.select({label:'初始推理强度'},'max')
  await ui.type({label:'模型 ID'},'no-such-model',{replace:true})
  assert.equal(ui.find({label:'初始推理强度'}),null)
  await ui.type({label:'模型 ID'},'claude-fable-5-2',{replace:true})
  assert.equal(ui.find({label:'初始推理强度'}).props.value,'default')
  await ui.select({label:'初始推理强度'},'xhigh')
  await ui.press({text:'保存共享 API'})
  assert.equal(calls.at(-1).effort,'xhigh')
  assert.deepEqual(ui.errors,[])
  assert.deepEqual(ui.warnings,[])
 }finally{await ui.unmount()}
})
