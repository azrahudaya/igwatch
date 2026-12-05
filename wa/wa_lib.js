// Shared client for the igwatch WhatsApp sender.
const path = require('path');
const { Client, LocalAuth } = require('whatsapp-web.js');

const SESSION = process.env.IGW_WA_SESSION || path.join(__dirname, '..', 'data', 'wa-session');
const CHROME = process.env.IGW_CHROME || '/usr/bin/google-chrome';

function makeClient() {
  const client = new Client({
    authStrategy: new LocalAuth({ dataPath: SESSION }),
    puppeteer: {
      headless: true,
      executablePath: CHROME,
      args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu'],
    },
  });
  // The scripts own the QR display: wa_pair draws it in the terminal,
  // wa_qr writes a PNG. Printing here too would draw it twice.
  client.on('auth_failure', (m) => {
    console.error('AUTH_FAILURE', m);
    process.exit(2);
  });
  client.on('disconnected', (r) => {
    console.error('DISCONNECTED', r);
    process.exit(3);
  });
  return client;
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

module.exports = { makeClient, sleep, SESSION };
