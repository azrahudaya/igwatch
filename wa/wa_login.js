// Pair a phone number with this machine. Scan the QR once with WhatsApp.
// Writes data/wa.json with the linked number so the sender knows who it is.
const fs = require('fs');
const path = require('path');
const qrcode = require('qrcode-terminal');
const { makeClient } = require('./wa_lib');

const OUT = path.join(__dirname, '..', 'data', 'wa.json');
const client = makeClient();

client.on('qr', (qr) => {
  process.stdout.write('\x1b[2J\x1b[H');
  console.log('scan with WhatsApp > Linked devices\n');
  qrcode.generate(qr, { small: true });
});

client.on('ready', async () => {
  const info = client.info;
  const state = fs.existsSync(OUT) ? JSON.parse(fs.readFileSync(OUT, 'utf8')) : {};
  state.number = info.wid.user;
  state.name = info.pushname || '';
  state.linked_at = new Date().toISOString();
  fs.writeFileSync(OUT, JSON.stringify(state, null, 1));
  console.log(`LINKED ${info.wid.user} ${info.pushname || ''}`);
  await client.destroy();
  process.exit(0);
});

client.initialize();
