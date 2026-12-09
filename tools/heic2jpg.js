// Usage: node heic2jpg.js in.heic out.jpg   (iPhone photos -> JPEG Claude can read)
const fs = require('fs');
const convert = require('heic-convert');
(async () => {
  const out = await convert({ buffer: fs.readFileSync(process.argv[2]), format: 'JPEG', quality: 0.85 });
  fs.writeFileSync(process.argv[3], Buffer.from(out));
})().catch((e) => { console.error(String(e)); process.exit(1); });
