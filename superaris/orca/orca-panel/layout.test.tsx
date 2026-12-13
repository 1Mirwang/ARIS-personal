import { assert, mockHost, mount, test } from 'orca/testing'
import * as panel from './panel'
const path = 'D:/research/example'
const official = { id: 'codex/native-chatgpt', label: 'ChatGPT 官方订阅', agent: 'codex', models: ['official-model'], source: 'official', ready: true }
const api = { id: 'codex/aiping-codex', label: 'AI Ping · Codex', agent: 'codex', models: ['work-model'], endpoint: 'https://aiping.cn/api/v1', preset: 'aiping-codex', ready: true }
const option = { id: 'aiping', label: 'AI Ping', surfaces: ['chat', 'terminal'], profiles: [api.id] }
const clients = [{id:'codex',label:'Codex',channels:[{id:'official',label:'官方订阅',surfaces:['chat','terminal'],profiles:[]}, option]}, {id:'pi',label:'Pi',channels:[option]}]
const choice = card => ({profile:card.id, model:card.models[0]})
const record = (card, role) => ({model:card.models[0],provider:card.label,profileId:card.id,agent:card.agent,verified:true,
  surface:'chat',chatAgent:role==='main'?'codex':'pi',canApplyRoute:role!=='main',canRestartChat:true,sessionId:role})
const roles = {main:choice(official),engineer:choice(api),writer:choice(api)}
const binding = {path,exists:true,bound:true,canRecoverTeam:true,roles:{main:record(official,'main'),engineer:record(api,'engineer'),writer:record(api,'writer')}}
const media = {profiles:[{...api,route:'aiping'}],models:{aiping:{image:[{id:'Doubao-Seedream-5.5'}],video:[{id:'video-model'}]}}}
const catalog = {profiles:[official,api],roles,project:binding,standalone:clients,media,surface:'chat'}
function harness(answers={}) {
  const calls = []
  const host = mockHost({requests:{
    catalog:()=>catalog,
    'media-projects':()=>({current:path,projects:[{path,label:'example'}]}),
    'media-target':()=>({path,folder:path+'/outputs'}),
    submit:body=>{calls.push(body);return {id:'job'}},
    job:()=>({state:'done',result:answers[calls.at(-1).action] || {message:'操作完成'}}),
    'save-api':body=>{calls.push({action:'save-api',body});return {...catalog,profile:api.id,message:'已保存'}},
  }})
  return {calls,host}
}
test('team opens role settings, tests and applies a draft, and offers existing binding recovery',async()=>{
  const {calls,host}=harness({'apply-role-route':{message:'已应用',project:{...binding,roles:{...binding.roles,engineer:{...binding.roles.engineer,model:'new-model'}}}},
    'recover-team':{message:'已恢复',project:binding}})
  const ui=await mount(panel,{host})
  try{
    assert.equal(ui.findAll({text:'配置'}).length,3)
    await ui.press(ui.findAll({text:'配置'})[1])
    await ui.type({label:'工程模型'},'new-model',{replace:true})
    await ui.press({text:'测试线路'})
    assert.ok(ui.find({text:'测试通过'}))
    await ui.press({text:'应用到工程'})
    assert.deepEqual(calls.at(-1),{action:'apply-role-route',payload:{project:path,role:'engineer',choice:{profile:api.id,model:'new-model'}}})
    await ui.toggle(ui.findAll({type:'Collapsible'}).find(item=>item.props.title==='项目工具'))
    await ui.press({text:'恢复已有会话绑定'})
    assert.equal(calls.at(-1).action,'recover-team')
    assert.deepEqual(ui.errors,[])
    assert.deepEqual(ui.warnings,[])
  }finally{await ui.unmount()}
})
test('solo and media retain their correct native chat selections',async()=>{
  const {calls,host}=harness()
  const ui=await mount(panel,{host})
  try{
    await ui.select({label:'SuperARIS 面板'},'solo')
    await ui.select({label:'渠道'},'aiping')
    assert.equal(ui.findAll({label:'API 配置'}).length,0)
    await ui.press({text:'测试线路'})
    assert.equal(calls.at(-1).action,'standalone-test')
    await ui.press({text:'在 Orca 打开'})
    assert.equal(calls.at(-1).payload.surface,'chat')
    await ui.select({label:'SuperARIS 面板'},'media')
    await ui.select({label:'媒体类型'},'video')
    assert.ok(ui.find({text:path+'/outputs'}))
    await ui.type({label:'媒体模型 ID'},'custom-video',{replace:true})
    await ui.press({text:'在 Orca 打开'})
    assert.equal(calls.at(-1).action,'media-launch')
    assert.equal(calls.at(-1).payload.project,path)
    assert.equal(calls.at(-1).payload.kind,'video')
    assert.equal(calls.at(-1).payload.model,'custom-video')
    assert.deepEqual(ui.errors,[])
    assert.deepEqual(ui.warnings,[])
  }finally{await ui.unmount()}
})
test('shared API editor accepts a key and returns to the profiles',async()=>{
  const {calls,host}=harness()
  const ui=await mount(panel,{host})
  try{
    await ui.select({label:'SuperARIS 面板'},'api')
    await ui.press({text:'编辑配置'})
    await ui.type({label:'API Key'},'fixture-only-key',{replace:true})
    await ui.press({text:'保存共享 API'})
    assert.equal(calls.at(-1).body.key,'fixture-only-key')
    assert.ok(ui.find({text:api.label}))
    assert.deepEqual(ui.errors,[])
    assert.deepEqual(ui.warnings,[])
  }finally{await ui.unmount()}
})
