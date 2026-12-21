// Isolated stock gateway only; the browser cannot resolve external targets.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const port=Number(process.env.QA_TLS_PORT);
assert(Number.isSafeInteger(port)&&port>1024&&port<65536);
assert.equal(process.env.QA_SIMULATOR,'isolated');
const origin='https://gateway.example.com';
(async()=>{
  const browser=await chromium.launch({headless:true,args:['--no-proxy-server',
    '--host-resolver-rules=MAP gateway.example.com 127.0.0.1:'+port+', MAP * ~NOTFOUND']});
  try{
    const page=await browser.newPage({ignoreHTTPSErrors:true});
    await page.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
    page.setDefaultTimeout(15000);
    await page.goto(origin+'/meta-admin/users');
    const authenticated=await page.evaluate(async login=>{
      const res=await fetch('/api/user/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(login)});
      return res.ok&&(await res.json()).success;
    },{username:process.env.QA_LOGIN,password:process.env.QA_PASSWORD});
    assert(authenticated);
    page.on('dialog',dialog=>dialog.accept());

    await page.click('#chList');
    await page.locator('#chResult').filter({hasText:'已重新读取'}).waitFor();
    await page.click('#chNew');
    await page.fill('#chName','test-channel');
    await page.fill('#chPriority','30');
    await page.fill('#chKey',process.env.QA_FIXTURE);
    await page.check('#chEnable');
    await page.click('#chSave');
    try{
      await page.locator('#chRows article').filter({hasText:'test-channel'}).filter({hasText:'已同步'}).waitFor({timeout:25000});
    } catch {throw Error('create: '+(await page.locator('#chResult').innerText()).slice(0,100))}
    assert.equal(await page.inputValue('#chKey'),'');
    await page.reload();
    await page.click('#chList');
    await page.locator('#chRows article').filter({hasText:'test-channel'}).waitFor();
    assert(!(await page.content()).includes(process.env.QA_FIXTURE));
    console.log('PASS Chromium channel creation, encrypted synchronization, cleared fields and reload');
  }finally{await browser.close()}
})().catch(e=>{console.error(e.message);process.exitCode=1});
