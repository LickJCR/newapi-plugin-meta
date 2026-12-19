// Isolated TLS loopback only. No external requests and no persisted browser profile.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const port=Number(process.env.QA_TLS_PORT);
const uid=Number(process.env.QA_UID);
assert(Number.isSafeInteger(port)&&port>1024&&port<65536&&Number.isSafeInteger(uid)&&uid>0);
assert.equal(process.env.QA_SIMULATOR,'isolated');
(async()=>{
  const browser=await chromium.launch({headless:true,args:['--no-proxy-server',
    '--host-resolver-rules=MAP qa.test 127.0.0.1:'+port+', MAP * ~NOTFOUND']});
  try{
    const page=await browser.newPage({ignoreHTTPSErrors:true});
    await page.route('**/*',route=>new URL(route.request().url()).origin==='https://qa.test'?route.continue():route.abort());
    page.setDefaultTimeout(10000);
    await page.goto('https://qa.test/meta-admin/users');
    const authenticated=await page.evaluate(async login=>{
      const res=await fetch('/api/user/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(login)});
      return res.ok&&(await res.json()).success;
    },{username:process.env.QA_LOGIN,password:process.env.QA_PASSWORD});
    assert(authenticated);
    page.on('dialog', dialog=>dialog.accept());
    const query=async()=>{
      await page.locator('#uid').fill(String(uid));
      await page.locator('#load').click();
      await page.locator('#save:enabled').waitFor();
    };
    await query();
    assert.equal(await page.locator('#mode').inputValue(),'account');
    for(const mode of ['token','account']){
      await page.locator('#mode').selectOption(mode);
      await page.locator('#save').click();
      await page.locator('#status').filter({hasText:'已保存'}).waitFor();
      await page.reload();
      await query();
      assert.equal(await page.locator('#mode').inputValue(),mode);
    }
    await page.locator('#sync').click();
    await page.locator('#counts').filter({hasText:'历史任务'}).waitFor();
    console.log('PASS native login, query, change, reload, restore and synchronize');
  } finally {await browser.close()}
})().catch(e=>{console.error(e.message);process.exitCode=1});
