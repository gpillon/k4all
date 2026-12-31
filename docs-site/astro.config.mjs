// Makes the site of one release. bootc/upgrade/docs-site.py put its text into src/content/, and
// its name, address, colours and menu into src/made/: docs/documentation-site.md.
import starlight from '@astrojs/starlight';
import { satteri } from '@astrojs/markdown-satteri';
import { defineConfig } from 'astro/config';
import release from './src/made/release.json' with { type: 'json' };

// The code in the colours of the site: words, texts, comments. Nothing else has a colour.
const code = (type) => {
	const colour = release.colours[type];
	return {
		name: `k4all-${type}`,
		type,
		colors: { 'editor.background': colour.card, 'editor.foreground': colour.text },
		tokenColors: [
			{
				scope: ['comment', 'punctuation.definition.comment'],
				settings: { foreground: colour.quiet, fontStyle: '' },
			},
			{ scope: ['string.quoted'], settings: { foreground: colour.green } },
			{
				scope: ['entity.name.tag', 'support.type.property-name', 'keyword.control',
					'variable.parameter.option', 'constant.other.option'],
				settings: { foreground: colour.link },
			},
		],
	};
};

// A place of its own for each table: a wide one scrolls there, and never moves the page.
const tables = {
	name: 'k4all-tables',
	element: {
		filter: ['table'],
		visit(node, context) {
			context.wrapNode(node, {
				type: 'element', tagName: 'div', properties: { className: ['table'] }, children: [],
			});
		},
	},
};

export default defineConfig({
	site: release.host,
	base: `${release.base}/${release.tag}`,
	trailingSlash: 'always',
	devToolbar: { enabled: false },
	// a page is asked for when somebody goes there
	prefetch: false,
	markdown: {
		// the text stays as it is at the tag: -- in a sentence is an option of a command
		processor: satteri({ features: { smartPunctuation: false }, hastPlugins: [tables] }),
	},
	integrations: [
		starlight({
			title: 'k4all documentation',
			customCss: ['./src/made/colours.css', './src/styles/k4all.css'],
			components: {
				Banner: './src/components/Banner.astro',
				Footer: './src/components/Footer.astro',
				Head: './src/components/Head.astro',
				Header: './src/components/Header.astro',
				MobileMenuFooter: './src/components/MobileMenuFooter.astro',
				PageTitle: './src/components/PageTitle.astro',
			},
			sidebar: release.sidebar,
			credits: false,
			// the pages are answers, and no book to read from the first to the last
			pagination: false,
			// GitHub Pages has one page 404 for all of the site
			disable404Route: true,
			head: [
				{ tag: 'meta', attrs: { name: 'referrer', content: 'no-referrer' } },
				{ tag: 'link', attrs: { rel: 'icon', href: 'data:,' } },
			],
			expressiveCode: {
				themes: [code('dark'), code('light')],
				defaultProps: { frame: 'none' },
				styleOverrides: {
					borderRadius: '0.25rem',
					frames: { frameBoxShadowCssValue: 'none' },
					borderWidth: '0px',
					codeFontSize: '0.875rem',
					codeLineHeight: '1.6',
					codePaddingInline: '1.1rem',
					codePaddingBlock: '0.85rem',
				},
			},
		}),
	],
});
