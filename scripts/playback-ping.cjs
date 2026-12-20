// SPDX-License-Identifier: MIT
// Node 20+. Six HTTP/2 PING frames. No HTTP requests, authentication, or media.
const {once} = require('node:events');
const {isIPv4} = require('node:net');
const {connect} = require('node:http2');
const {setTimeout: pause} = require('node:timers/promises');

async function ping(host) {
  if (!/^(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,63}$/.test(host)) throw Error('hostname');
  const opts = {servername:host, rejectUnauthorized:true};
  const ip = process.env.META_SEEK_ADDRESS;
  if (ip) {
    if (!isIPv4(ip)) throw Error('address');
    opts.family = 4;
    opts.lookup = (_, options, done) => done(null, ip, 4);
  }
  const begin = performance.now();
  const client = connect('https://' + host, opts);
  const limit = setTimeout(() => client.destroy(Error('timed out')), 30000);
  client.on('error', () => {});
  try {
    await once(client, 'remoteSettings');
    if (!client.socket.authorized || client.alpnProtocol !== 'h2') throw Error('TLS or HTTP/2');
    const setup = Math.round(performance.now() - begin);
    const samples = [];
    for (let i=0; i<6; i++) {
      const ms = await new Promise((resolve, reject) => {
        client.ping((err, duration) => err ? reject(err) : resolve(duration));
      });
      samples.push(Math.round(ms * 10) / 10);
      if (i<5) await pause(180);
    }
    const sorted = [...samples].sort((a,b)=>a-b);
    console.log(JSON.stringify({host, setup_ms:setup, ping_ms:samples,
      median_ms:Math.round((sorted[2]+sorted[3])*5)/10}));
  } finally {
    clearTimeout(limit);
    client.destroy();
  }
}
async function main() {
  const hosts = process.argv.slice(2);
  if (!hosts.length || hosts.length>2) throw Error('usage');
  for (const host of hosts) await ping(host);
}
main().catch(() => {
  console.error('请用 node scripts/playback-ping.cjs 主域名 [兼容域名]，核实 TLS 与 HTTP/2。');
  process.exitCode=1;
});
