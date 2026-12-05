// Pair WhatsApp by scanning a QR printed here, in your own terminal.
//
//   cd ~/Projects/igwatch/wa && node wa_pair.js
//   cd ~/Projects/igwatch/wa && node wa_pair.js --big
//
// The QR is redrawn in place on every refresh, so the newest one is always the
// block on screen. Nothing else runs until the phone links, then data/wa.json
// gets the number and the process exits.
const fs = require('fs');
const path = require('path');
const QR = require('qrcode');
const qrcode = require('qrcode-terminal');
const { makeClient } = require('./wa_lib');

const STATE = path.join(__dirname, '..', 'data', 'wa.json');
const PNGFALLBACK = path.join(__dirname, '..', 'data', 'wa-qr.png');
const big = process.argv.includes('--big');
const wantPng = process.argv.includes('--png');

function draw(qr, n) {
  process.stdout.write('\x1b[2J\x1b[H');
  console.log('lamarin radar - WhatsApp pairing\n');
  console.log('phone: WhatsApp > Settings > Linked devices > Link a device\n');
  qrcode.generate(qr, { small: !big });
  console.log(`\nQR #${n}. It refreshes by itself; scan the block above. Ctrl+C to stop.`);
  if (wantPng) {
    QR.toFile(PNGFALLBACK, qr, { width: 720, margin: 5 })
      .then(() => console.log(`also written to ${PNGFALLBACK}`))
      .catch(() => {});
  }
}

let n = 0;
const client = makeClient();

client.on('qr', (qr) => {
  n += 1;
  draw(qr, n);
});

client.on('ready', async () => {
  const info = client.info;
  const state = fs.existsSync(STATE) ? JSON.parse(fs.readFileSync(STATE, 'utf8')) : {};
  state.number = info.wid.user;
  state.name = info.pushname || '';
  state.linked_at = new Date().toISOString();
  fs.writeFileSync(STATE, JSON.stringify(state, null, 1));
  console.log(`\nLINKED ${info.wid.user} ${info.pushname || ''}`);
  console.log('next: node wa_group.js --number 628xxxxxxxxxx --name "Radar Info"');
  await client.destroy();
  process.exit(0);
});

client.on('auth_failure', (m) => {
  console.log(`\nAUTH_FAILURE ${m}`);
  process.exit(2);
});

client.initialize();
