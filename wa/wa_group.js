// Create the radar group and remember its id.
//   node wa_group.js --number 628123456789 --name "Radar Info"
const fs = require('fs');
const path = require('path');
const { makeClient } = require('./wa_lib');

const OUT = path.join(__dirname, '..', 'data', 'wa.json');

function arg(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 ? process.argv[i + 1] : fallback;
}

const number = (arg('number') || '').replace(/[^0-9]/g, '');
const name = arg('name', 'Radar Info');

if (!number) {
  console.error('need --number 628... as the second member of the group');
  process.exit(2);
}

const client = makeClient();

client.on('ready', async () => {
  try {
    const self = client.info.wid.user;
    let participants = [];
    if (number === self) {
      console.error(`SELF_NUMBER ${number} is the account sending, WhatsApp needs one other member.`);
      console.error('pass --number of a different phone, or run wa_join.js with an invite link');
      await client.destroy();
      process.exit(2);
    } else {
      const jid = `${number}@c.us`;
      const ok = await client.isRegisteredUser(jid);
      if (!ok) {
        console.error(`NUMBER_NOT_ON_WHATSAPP ${number}`);
        await client.destroy();
        process.exit(3);
      }
      participants = [jid];
    }

    const group = await client.createGroup(name, participants);
    // The library returns a CreateGroupResult, or a plain string when it fails.
    if (typeof group === 'string') {
      console.error(`CREATE_FAILED ${group}`);
      console.error('hint: the number may reject group invites, or group creation is rate limited');
      await client.destroy();
      process.exit(4);
    }
    const gid = group.gid?._serialized || group.id?._serialized || group.gid || group.id;
    if (!gid) {
      console.error('CREATE_FAILED no gid in result:', JSON.stringify(group).slice(0, 300));
      await client.destroy();
      process.exit(4);
    }
    const code = await client.getInviteCode(gid);
    const existing = fs.existsSync(OUT) ? JSON.parse(fs.readFileSync(OUT, 'utf8')) : {};
    const state = { ...existing, group_id: gid, group_name: name,
                    group_invite: code ? `https://chat.whatsapp.com/${code}` : '',
                    created_at: new Date().toISOString() };
    fs.writeFileSync(OUT, JSON.stringify(state, null, 1));
    console.log(`GROUP_ID ${gid}`);
    if (code) console.log(`INVITE https://chat.whatsapp.com/${code}`);
    await client.destroy();
    process.exit(0);
  } catch (e) {
    console.error('CREATE_FAILED', e.message);
    await client.destroy();
    process.exit(4);
  }
});

client.initialize();
