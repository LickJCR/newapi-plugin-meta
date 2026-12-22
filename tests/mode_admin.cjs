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
    async function click(id,needle){
      await page.locator('#'+id).click();
      const report=page.locator('#pluginReport');
      try{await report.filter({hasText:needle}).waitFor()}
      catch{throw Error(id+' failed: '+await report.innerText())}
    }
    await click('pluginCheck','自动识别 · 当前生效 完整转发');
    await page.click('#reviewStart');
    await page.waitForFunction(()=>document.getElementById('reviewOut').textContent.includes('本页待核对 0 条'));
    assert(await page.isDisabled('#reviewNext'));
    assert(await page.isDisabled('#pluginApply'));
    await page.selectOption('#pluginMode','images');
    await click('pluginCheck','暂不能切换');
    assert(await page.isDisabled('#pluginApply'));
    await page.selectOption('#pluginMode','provider');
    await click('pluginCheck','初步检查通过');
    await click('pluginApply','切换成功');
    await click('pluginUndo','初步检查通过');
    assert.equal(await page.inputValue('#pluginMode'),'auto');
    await click('pluginApply','切换成功');
    await page.reload();
    await click('pluginCheck','自动识别 · 当前生效 完整转发');
    console.log('PASS Chromium login, inspect, unsafe downgrade blocked, provider override, undo and reload');
  }finally{await browser.close()}
})().catch(e=>{console.error(e.message);process.exitCode=1});
