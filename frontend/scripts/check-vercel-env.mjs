const isVercelBuild = process.env.VERCEL === '1';
if (!isVercelBuild) process.exit(0);

const environment = process.env.VITE_DEPLOY_ENV;
const apiBaseUrl = process.env.VITE_API_BASE_URL;
const websocketBaseUrl = process.env.VITE_WEBSOCKET_BASE_URL;
const expected = {
  dev: {
    api: 'https://api.dev.voice.elvoryx.in',
    websocket: 'https://media.dev.voice.elvoryx.in',
  },
  prod: {
    api: 'https://api.voice.elvoryx.in',
    websocket: 'https://media.voice.elvoryx.in',
  },
};

if (!Object.hasOwn(expected, environment)) {
  throw new Error('Set VITE_DEPLOY_ENV to dev or prod in the Vercel environment settings.');
}
if (apiBaseUrl !== expected[environment].api) {
  throw new Error(`VITE_API_BASE_URL must be ${expected[environment].api} for ${environment}.`);
}
if (websocketBaseUrl !== expected[environment].websocket) {
  throw new Error(`VITE_WEBSOCKET_BASE_URL must be ${expected[environment].websocket} for ${environment}.`);
}
console.log(`Vercel environment configuration is valid for ${environment}.`);
