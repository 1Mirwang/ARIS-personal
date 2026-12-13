import { assert, mockHost, mount, test } from 'orca/testing'
import * as panel from './panel'

const path='D:/project/example'
const binding={path, bound:true, receiver:'disabled', roles:{}, canRecoverTeam:true}
test('a disabled receiver can be enabled from its warning and confirms running',async()=>{
  let submitted
  const host=mockHost({requests:{
    catalog:()=>({profiles:[],roles:{},project:binding}),
    submit:body=>{submitted=body;return {id:'test'}},
    job:()=>({state:'done',result:{message:'已恢复',project:{...binding,receiver:'running'}}}),
  }})
  const ui=await mount(panel,{host})
  try{
    assert.ok(ui.find({text:'团队接收器已停用'}))
    await ui.press({text:'启用接收器'})
    assert.equal(submitted.action,'resume-receiver')
    assert.equal(submitted.payload.project,path)
    assert.ok(ui.find({text:'团队接收器运行中'}))
    assert.equal(ui.find({text:'启用接收器'}),null)
    assert.deepEqual(ui.errors,[])
    assert.deepEqual(ui.warnings,[])
  }finally{await ui.unmount()}
})
