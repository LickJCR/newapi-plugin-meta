// Only called by customer_path.py, using generated credentials and a fresh profile.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const q = JSON.parse(fs.readFileSync(0, 'utf8'))
assert.equal(process.env.QA_SIMULATOR, 'isolated')
assert.equal(q.meta_key, 'fixture-ui-meta-13')
assert(q.port > 1024 && q.port < 65536 && Number.isInteger(q.port))
const base = 'https://gateway.example.com'

async function test(page) {
  const button = name => page.getByRole('button', { name, exact: true })
  const text = value => page.getByText(value, { exact: true })
  const field = name => page.locator('[name="' + name + '"]')
  const visit = sub => page.goto(base + sub, {waitUntil: 'domcontentloaded'})
  page.setDefaultTimeout(12000)
  await page.route('**/*', route => new URL(route.request().url()).origin === base ?
    route.continue() : route.abort())
  await visit('/login')
  await field('username').fill(q.username)
  await field('password').fill(q.password)
  await button('登录').click()
  await page.waitForURL(url => url.pathname !== '/login')
  await text('API 密钥').first().waitFor()
  if (q.phase === 'install') {
    await visit('/task-plugins')
    await text('已安装').first().click()
    await button('上传插件').click()
    await page.locator('input[accept*=".js"]').setInputFiles(path.join(__dirname, '..', 'plugin.js'))
    await button('上传').click()
    await text('插件版本已激活').waitFor()
    await button('关闭').click()
    await text('meta-muse-video').waitFor()
    await visit('/channels')
    await button('创建渠道').click()
    await text('Meta').click()
    await field('name').fill('Meta-Customer')
    assert.equal(await field('base_url').inputValue(), 'https://api.meta.ai')
    await field('key').fill(q.meta_key)
    await button('从上游获取').click()
    await text('已获取 12 个模型').waitFor()
    await text('已选 1 个模型').waitFor()
    await text('请求与响应').click()
    const passthrough = page.locator('div').filter({has: text('透传请求体')})
      .filter({has: page.getByRole('switch')}).last().getByRole('switch')
    await passthrough.click()
    await button('确认开启透传').click()
    await text('其他设置').click()
    await field('remark').fill('Keep existing note')
    await text('路由与映射').click()
    await field('test_model').fill('muse-catalog-check')
    await field('priority').fill('9')
    await field('weight').fill('3')
    await button('创建渠道').last().click()
    await text('渠道创建成功').waitFor()
  } else if (q.phase === 'pricing') {
    const example = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'examples/prices-usd.json')))
    const video = example.model_expressions['muse-video-2.0']
    const save = async () => {
      await button('保存模型价格').last().click()
      await button('确认保存').click()
      await text('模型定价已保存').waitFor()
    }
    await visit('/system-settings/billing/model-pricing')
    await text('muse-video-2.0').click()
    await text('默认价格').waitFor()
    await text('可视化编辑器').last().click()
    await text('表达式编辑器').last().click()
    const editor = page.locator('textarea:visible').first()
    await editor.fill(video)
    await text('Meta').last().click()
    await text('沿用模型级表达式').waitFor()
    await page.getByRole('switch').last().click()
    await editor.fill(example.plugin_expressions['meta-muse-video::muse-video-2.0'])
    await save()
    await page.reload()
    await button('添加模型').first().click()
    await page.getByPlaceholder('gpt-4', {exact: true}).fill('muse-catalog-check')
    await text('按次（已弃用）').last().click()
    await page.getByPlaceholder('0.01', {exact: true}).fill('0')
    await save()
  } else if (q.phase === 'keys') {
    await visit('/channels')
    await button('测试连接').click()
    await text('渠道 Meta-Customer 测试成功').waitFor()
    const isList = r => r.request().method() === 'GET' && new URL(r.url()).pathname === '/api/token/'
    const opened = page.waitForResponse(isList)
    await text('API 密钥').click()
    assert.ok((await opened).ok())
    await button('创建 API 密钥').click()
    // The key drawer hydrates group defaults asynchronously and resets
    // partially typed fields. Wait for the form to finish loading.
    await field('name').waitFor()
    await page.waitForLoadState('networkidle')
    await page.getByRole('switch').last().click()
    await text('选择一个分组').click()
    await text('default').click()
    await field('tokenCount').fill('2')
    await field('remain_quota_dollars').fill('24')
    await field('remain_quota_dollars').blur()
    await page.waitForLoadState('networkidle')
    await field('name').fill('Journey')
    assert.equal(await field('tokenCount').inputValue(), '2')
    assert.equal(Number(await field('remain_quota_dollars').inputValue()), 24)
    const submitted = page.waitForResponse(isList)
    await button('保存更改').click()
    assert.equal((await (await submitted).json()).data.total, 2)
    await page.getByText(/Journey/).first().waitFor()
  } else {
    assert.equal(q.phase,'admin')
    page.on('response', res => {
      if (res.status() >= 400 && ['/api/user/auth/refresh', '/meta-admin/users'].includes(new URL(res.url()).pathname))
        console.warn('Admin request returned', new URL(res.url()).pathname, res.status())
    })
    page.on('pageerror', e => console.warn('Admin page exception', e.name))
    page.on('dialog', dialog => dialog.accept())
    await visit('/meta-admin/users')
    await page.locator('#pRead').click()
    await page.locator('#pSave:enabled').waitFor()
    assert.equal(await page.locator('#pMode').inputValue(), 'demand')
    await page.locator('#diag').click()
    await page.locator('#diagText').filter({hasText:'192 KiB'}).waitFor({timeout:30000})
    assert.equal(await page.locator('#lease').inputValue(), '1')
    assert.equal(await page.locator('#readyLinks').inputValue(), '1')
    for (const [profile,burst,lease,link,flow,trace] of [['half','32','0','0','flush','1'],['','0','1','1','','0']]) {
      const entries = {codec:profile,burst,lease,readyLinks:link,flow,trace}
      for (const [id, value] of Object.entries(entries)) await page.locator('#'+id).selectOption(value)
      await page.locator('#pSave').click()
      await page.locator('#pResult').filter({hasText:'已保存'}).waitFor()
      await page.reload()
      await page.locator('#pRead').click()
      await page.locator('#pSave:enabled').waitFor()
      for(const [id, value] of Object.entries(entries)) assert.equal(await page.locator('#'+id).inputValue(),value)
    }
    console.log('PASS authenticated traffic diagnosis and opt-in playback settings persisted and restored')
    for (const flag of ['off','early','inherit']) {
      if (flag === 'off') {
        await page.locator('#pUser').fill(String(q.uid))
        await page.locator('#pQuery').click()
        await page.locator('#pApply:enabled').waitFor()
      }
      await page.locator('#pOverride').selectOption(flag)
      await page.locator('#pApply').click()
      await page.locator('#pResult').filter({hasText: '已保存'}).waitFor()
      if (flag === 'early') {
        await page.reload()
        await page.locator('#pRead').click()
        await page.locator('#pSave:enabled').waitFor()
      }
      await page.locator('#pUser').fill(String(q.uid))
      await page.locator('#pQuery').click()
      await page.locator('#pApply:enabled').waitFor()
      assert.equal(await page.locator('#pOverride').inputValue(), flag)
    }
    await page.locator('#summary').filter({hasText:'并发合并'}).waitFor()
    await page.locator('#summary').filter({hasText:'播放池回源正文'}).waitFor()
    await page.locator('#pClear').click()
    await page.locator('#pResult').filter({hasText: '已清理'}).waitFor()
    console.log('PASS dashboard preview read, mode override, persistence, inherit and clear')
    await page.locator('#sync').click()
    await page.locator('#counts').filter({hasText: '历史任务'}).waitFor()
    for (const mode of ['token', 'account']) {
      await page.locator('#uid').fill(String(q.uid))
      await page.locator('#load').click()
      await page.locator('#save:enabled').waitFor()
      assert.notEqual(await page.locator('#mode').inputValue(), mode)
      await page.locator('#mode').selectOption(mode)
      await page.locator('#save').click()
      await page.locator('#status').filter({hasText: '已保存'}).waitFor()
      await page.reload()
    }
  }
}
;(async () => {
  const browser = await chromium.launch({headless: true, args: ['--no-proxy-server',
    '--host-resolver-rules=MAP gateway.example.com 127.0.0.1:' + q.port + ', MAP * ~NOTFOUND']})
  try {
    await test(await browser.newPage({locale: 'zh-CN', ignoreHTTPSErrors: true,
      viewport: {width: 1550, height: 1024}}))
  } finally { await browser.close() }
})().catch(error => {
  // Never include the request, login form, HTML, trace or DOM in the report.
  console.error('Browser step failed', q.phase, error.name,
    String(error.stack).split('\n').find(line => line.includes('customer_ui.cjs:')))
  process.exitCode = 1
})
