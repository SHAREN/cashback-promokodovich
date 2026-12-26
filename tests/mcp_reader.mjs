// Independent stdlib-only Streamable HTTP MCP reader. Synthetic tokens arrive over stdin.
import assert from "node:assert/strict";
let input="";
for await(const chunk of process.stdin) input+=chunk;
const {port,path="/mcp",token,expected}=JSON.parse(input);
const url="http://127.0.0.1:"+port+path;
let session, protocol;
let id=0;
async function rpc(method,params={},notify=false){
 const headers={Authorization:"Bearer "+token,Accept:"application/json, text/event-stream","Content-Type":"application/json"};
 if(session) headers["Mcp-Session-Id"]=session;
 if(protocol) headers["Mcp-Protocol-Version"]=protocol;
 const resp=await fetch(url,{method:"POST",headers,body:JSON.stringify({jsonrpc:"2.0",...(!notify&&{id:++id}),method,params})});
 assert.ok(resp.ok, "MCP request rejected: "+resp.status);
 session=resp.headers.get("mcp-session-id")||session;
 if(notify) return;
 const text=await resp.text();
 const packet=resp.headers.get("content-type").includes("text/event-stream")
  ? text.split(/\r?\n/).filter(x=>x.startsWith("data:")).map(x=>x.slice(5).trim()).filter(Boolean).map(x=>JSON.parse(x)).find(x=>x.id===id)
  : JSON.parse(text);
 assert.ok(packet && !packet.error && !packet.result?.isError,"MCP response missing or rejected");
 return packet.result;
}
const init=await rpc("initialize",{protocolVersion:"2025-11-25",capabilities:{},clientInfo:{name:"standalone-test-reader",version:"1"}});
protocol=init.protocolVersion;
await rpc("notifications/initialized",{},true);
assert.equal((await rpc("tools/list")).tools.length,8);
const who=await rpc("tools/call",{name:"my_profile",arguments:{}});
assert.equal(who.structuredContent.profile,"primary");
const result=await rpc("tools/call",{name:"get_categories",arguments:{bank:"alfa",period:"2030-01"}});
assert.equal(result.structuredContent.selected[0].category,expected);
const cleanup=await fetch(url,{method:"DELETE",headers:{Authorization:"Bearer "+token,"Mcp-Session-Id":session,"Mcp-Protocol-Version":protocol}});
assert.ok(cleanup.ok);
console.log("independent Node reader: identity, tools, shared confirmed selection OK");
