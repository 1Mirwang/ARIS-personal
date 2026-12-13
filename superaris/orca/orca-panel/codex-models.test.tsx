import { assert, mockHost, mount, test } from 'orca/testing'
import * as panel from './panel'

const path = 'D:/example'
const previous = 'gpt-6.2-astra'
const target = 'gpt-6.3-astra'
const card = { id:'codex/native-chatgpt', label:'Codex', agent:'codex', source:'official',
  models:[previous], mainDefault:previous, ready:true }
const roles = { main:{ profile:card.id, model:previous } }
const standalone = [{ id:'codex', label:'Codex', channels:[
  {id:'official',label:'官方订阅',surfaces:['chat','terminal'],profiles:[]},
  {id:'relay',label:'新中转',surfaces:['chat','terminal'],profiles:[]}
] }]
test('Codex uses live Orca models in both pickers and preserves explicit model choices',async()=>{
  const calls=[]
  const host=mockHost({requests:{
    catalog:()=>({profiles:[card],roles,project:{path,bound:false,exists:true,roles:{}},standalone,surface:'chat'}),
    'codex-models':()=>({models:[target,previous,'future-model']}),
    submit:body=>{calls.push(body);return {id:'job'}},
    job:()=>({state:'done',result:{message:'已确认'}})
  }})
  const ui=await mount(panel,{host})
  try{
    await ui.press(ui.findAll({text:'配置'})[0])
    assert.equal(ui.find({label:'主控模型'}).props.value,previous)
    await ui.select({label:'主控模型'},target)
    await ui.press({text:'测试线路'})
    assert.equal(calls.at(-1).payload.model,target)
    await ui.select({label:'SuperARIS 面板'},'solo')
    await ui.select({label:'模型 ID'},'future-model')
    await ui.select({label:'模型 ID'},target)
    await ui.press({text:'在 Orca 打开'})
    assert.equal(calls.at(-1).action,'standalone-launch')
    assert.equal(calls.at(-1).payload.model,target)
    assert.equal(calls.at(-1).payload.channel,'official')
    await ui.select({label:'模型 ID'},'__manual__')
    await ui.type({label:'模型 ID'},'custom-model',{replace:true})
    await ui.select({label:'渠道'},'relay')
    await ui.type({label:'模型 ID'},'relay-model',{replace:true})
    await ui.select({label:'渠道'},'official')
    await ui.select({label:'模型 ID'},target)
    assert.deepEqual(ui.errors,[])
    assert.deepEqual(ui.warnings,[])
  }finally{await ui.unmount()}
})
