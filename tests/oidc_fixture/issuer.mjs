// Test-only OIDC authority. Keys and grants are ephemeral; binds only to localhost.
import https from "node:https";
import {readFileSync} from "node:fs";
import {generateKeyPairSync, randomBytes} from "node:crypto";
import Provider from "oidc-provider";
const [cert,key,port]=process.argv.slice(2);
const issuer="https://127.0.0.1:"+Number(port);
const resource="https://cashback.invalid/mcp";
const signing=generateKeyPairSync("rsa",{modulusLength:2048}).privateKey.export({format:"jwk"});
Object.assign(signing,{use:"sig",alg:"RS256",kid:"ephemeral-fixture"});
const provider=new Provider(issuer,{
 jwks:{keys:[signing]},cookies:{keys:[randomBytes(32).toString("hex")]},
 clients:[{client_id:"fixture-reader",application_type:"native",token_endpoint_auth_method:"none",
   response_types:["code"],grant_types:["authorization_code","refresh_token"],redirect_uris:["http://127.0.0.1:42177/callback"]}],
 clientDefaults:{id_token_signed_response_alg:"RS256"},
 features:{resourceIndicators:{enabled:true,useGrantedResource:()=>true,
   getResourceServerInfo:(_ctx,id)=>{if(id!==resource) throw Error("unknown fixture resource");
      return {scope:"cashback:read",audience:resource,accessTokenFormat:"jwt",accessTokenTTL:5,
        jwt:{sign:{alg:"RS256"}}};}}},
 scopes:["openid","offline_access"],pkce:{required:()=>true},
});
https.createServer({cert:readFileSync(cert),key:readFileSync(key)},provider.callback()).listen(Number(port),"127.0.0.1");
