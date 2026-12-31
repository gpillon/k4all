import { defineCollection } from 'astro:content';
import { docsLoader } from '@astrojs/starlight/loaders';
import { docsSchema } from '@astrojs/starlight/schema';

// The pages are made by bootc/upgrade/docs-site.py: they are not in git.
export const collections = {
	docs: defineCollection({ loader: docsLoader(), schema: docsSchema() }),
};
