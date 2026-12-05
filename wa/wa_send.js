// Send one lead as two messages: the poster first, then the short text.
//   node wa_send.js [--limit 10] [--dry-run]
const fs = require('fs');
const os = require('os');
const path = require('path');
const { MessageMedia } = require('whatsapp-web.js');
const { makeClient, sleep } = require('./wa_lib');

const DATA = path.join(__dirname, '..', 'data');
const STATE = path.join(DATA, 'wa.json');
const QUEUE = path.join(DATA, 'wa-queue.json');

function arg(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 ? process.argv[i + 1] : fallback;
}

const limit = parseInt(arg('limit', '10'), 10);
const dry = process.argv.includes('--dry-run');

if (!fs.existsSync(STATE)) {
  console.error('NO_SESSION run node wa_login.js first');
  process.exit(2);
}
const state = JSON.parse(fs.readFileSync(STATE, 'utf8'));
const groupId = state.group_id;
if (!groupId) {
  console.error('NO_GROUP run node wa_group.js --number 628... first');
  process.exit(2);
}

const queue = fs.existsSync(QUEUE) ? JSON.parse(fs.readFileSync(QUEUE, 'utf8')) : [];

async function fetchImage(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`image ${res.status}`);
  const type = res.headers.get('content-type') || 'image/jpeg';
  const buf = Buffer.from(await res.arrayBuffer());
  const ext = type.includes('png') ? '.png' : '.jpg';
  const file = path.join(os.tmpdir(), `igw-${Date.now()}${ext}`);
  fs.writeFileSync(file, buf);
  return file;
}

async function main() {
  const client = makeClient();
  client.initialize();
  await new Promise((resolve) => client.on('ready', resolve));

  const batch = queue.slice(0, limit);
  let sent = 0;
  // A person does not start typing the second the app opens.
  const warmup = 5000 + Math.random() * 20000;
  console.log(`WARMUP ${Math.round(warmup / 1000)}s`);
  await sleep(warmup);
  for (const item of batch) {
    if (dry) {
      console.log(`DRY ${item.shortcode} ${item.title || ''}`);
      sent += 1;
      continue;
    }
    try {
      // The poster is a bonus: a dead CDN link must not cost the lead its text.
      try {
        const source = item.file && fs.existsSync(item.file) ? item.file : item.img;
        if (source) {
          const file = item.file && fs.existsSync(item.file)
            ? item.file
            : await fetchImage(item.img);
          await client.sendMessage(groupId, MessageMedia.fromFilePath(file));
          if (file !== item.file) fs.unlinkSync(file);
          await sleep(4000 + Math.random() * 4000);
        }
      } catch (imgErr) {
        console.log(`IMAGE_FAILED ${item.shortcode} ${imgErr.message}`);
      }
      // Typing state for roughly as long as a human would need, then send.
      const chat = await client.getChatById(groupId);
      try {
        await chat.sendStateTyping();
        await sleep(Math.min(7000, 900 + item.text.length * 14));
      } catch (stateErr) {
        // typing state is cosmetic, never let it block the message
      }
      await client.sendMessage(groupId, item.text);
      try { await chat.clearState(); } catch (stateErr) {}
      sent += 1;
      console.log(`SENT ${item.shortcode}`);
      const gap = 25000 + Math.random() * 55000;
      if (sent % 3 === 0 && Math.random() < 0.6) {
        const rest = 4 * 60 * 1000 + Math.random() * 8 * 60 * 1000;
        console.log(`PAUSE ${Math.round(rest / 1000)}s`);
        await sleep(rest);
      } else {
        await sleep(gap);
      }
    } catch (e) {
      console.log(`FAILED ${item.shortcode} ${e.message}`);
      await sleep(3000);
    }
  }
  const rest = queue.slice(limit);
  fs.writeFileSync(QUEUE, JSON.stringify(rest, null, 1));
  console.log(`DONE sent=${sent} left=${rest.length}`);
  await client.destroy();
  process.exit(0);
}

main().catch((e) => {
  console.error('SEND_FAILED', e.message);
  process.exit(5);
});
