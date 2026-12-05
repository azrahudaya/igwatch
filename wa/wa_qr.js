// Save the pairing QR as a PNG so it can be scanned from the desktop,
// then wait until the phone links and write data/wa.json.
const fs = require('fs');
const path = require('path');
const QR = require('qrcode');
const { makeClient } = require('./wa_lib');

const OUT = path.join(__dirname, '..', 'data', 'wa-qr.png');
const STATE = path.join(__dirname, '..', 'data', 'wa.json');
const client = makeClient();

client.on('qr', async (qr) => {
  await QR.toFile(OUT, qr, { width: 720, margin: 5 });
  console.log(`QR_FILE ${OUT}`);
});

client.on('ready', async () => {
  const info = client.info;
  const state = fs.existsSync(STATE) ? JSON.parse(fs.readFileSync(STATE, 'utf8')) : {};
  state.number = info.wid.user;
  state.name = info.pushname || '';
  state.linked_at = new Date().toISOString();
  fs.writeFileSync(STATE, JSON.stringify(state, null, 1));
  console.log(`LINKED ${info.wid.user} ${info.pushname || ''}`);
  fs.unlinkSync(OUT);
  await client.destroy();
  process.exit(0);
});

client.initialize();
