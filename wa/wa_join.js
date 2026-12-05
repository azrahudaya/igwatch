// Join a group from an invite link and remember it.
//   node wa_join.js "https://chat.whatsapp.com/XXXXXXXX"
const fs = require('fs');
const path = require('path');
const { makeClient } = require('./wa_lib');

const OUT = path.join(__dirname, '..', 'data', 'wa.json');
const link = (process.argv[2] || '').trim();

if (!link) {
  console.error('usage: node wa_join.js "https://chat.whatsapp.com/XXXXXXXX"');
  process.exit(2);
}

const code = link.split('/').pop().split('?')[0];
const client = makeClient();

client.on('ready', async () => {
  try {
    const invite = await client.getInviteInfo(code);
    if (!invite || !invite.id) {
      console.error(`INVITE_INVALID ${code}`);
      await client.destroy();
      process.exit(3);
    }
    const gid = invite.id._serialized || invite.id;
    let joined = await client.getChatById(gid).catch(() => null);
    if (!joined) {
      await client.acceptInvite(code);
      await new Promise((r) => setTimeout(r, 2500));
      joined = await client.getChatById(gid).catch(() => null);
    }
    const state = fs.existsSync(OUT) ? JSON.parse(fs.readFileSync(OUT, 'utf8')) : {};
    state.group_id = gid;
    state.group_name = invite.groupName || invite.subject || '';
    state.group_invite = `https://chat.whatsapp.com/${code}`;
    state.joined_at = new Date().toISOString();
    fs.writeFileSync(OUT, JSON.stringify(state, null, 1));
    console.log(`GROUP_ID ${gid}`);
    console.log(`GROUP_NAME ${state.group_name}`);
  } catch (e) {
    console.error('JOIN_FAILED', e.message);
    await client.destroy();
    process.exit(4);
  }
  await client.destroy();
  process.exit(0);
});

client.initialize();
