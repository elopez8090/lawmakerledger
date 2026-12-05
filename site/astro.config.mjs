import { defineConfig } from 'astro/config';
import sitemap from '@astrojs/sitemap';

const built = new Date().toISOString();

export default defineConfig({
  site: 'https://lawmakerledger.com',
  trailingSlash: 'always',
  build: { format: 'directory' },
  integrations: [
    sitemap({
      // The search page is for visitors, not for Google; keep it (and the 404 page) out of the sitemap.
      filter: (page) => !/\/(search|404)\/?$/.test(new URL(page).pathname),
      // The site is rebuilt from fresh data every night, so every page carries the build date.
      serialize: (item) => ({ ...item, lastmod: built }),
    }),
  ],
});
