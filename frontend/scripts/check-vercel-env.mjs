const isVercelBuild = process.env.VERCEL === '1';
if (!isVercelBuild) process.exit(0);

const environment = process.env.VITE_DEPLOY_ENV;
const apiBaseUrl = process.env.VITE_API_BASE_URL;
const websocketBaseUrl = process.env.VITE_WEBSOCKET_BASE_URL;
const apiGatewayUrl = process.env.API_GATEWAY_URL;

if (!['dev', 'prod'].includes(environment)) {
  throw new Error('Set VITE_DEPLOY_ENV to dev or prod in the Vercel environment settings.');
}
if (apiBaseUrl !== '/api' && !/^https:\/\/[^/]+$/.test(apiBaseUrl || '')) {
  throw new Error('VITE_API_BASE_URL must be /api or a bare HTTPS API origin.');
}
if (!/^https:\/\/[^/]+\.run\.app$/.test(websocketBaseUrl || '') &&
    !/^https:\/\/[^/]+\.voice\.elvoryx\.in$/.test(websocketBaseUrl || '')) {
  throw new Error('VITE_WEBSOCKET_BASE_URL must be a Cloud Run URL or a legacy voice.elvoryx.in URL.');
}
if (apiBaseUrl === '/api' && !/^https:\/\/[^/]+\.gateway\.dev$/.test(apiGatewayUrl || '')) {
  throw new Error('Set API_GATEWAY_URL to the generated HTTPS API Gateway hostname when VITE_API_BASE_URL is /api.');
}
console.log(`Vercel endpoint configuration is valid for ${environment}.`);
