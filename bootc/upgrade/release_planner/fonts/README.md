# The typeface of the status page

`SofiaSans.woff2` is Sofia Sans 4.101, by the Sofia Sans Project Authors, under the
SIL Open Font License 1.1 (`SofiaSans-OFL.txt`). The licence has no reserved font
name, so a smaller file may keep the name. `site.py` puts it into each page.

It is made from `ofl/sofiasans/SofiaSans[wght].ttf` of
[google/fonts](https://github.com/google/fonts) at
`908abf808ab570ee90f11bed86c9e3639298c433`, with fonttools and brotli: the weights
that the pages use, and Latin letters.

```bash
fonttools varLib.instancer 'SofiaSans[wght].ttf' wght=400:800 -o SofiaSans-400-800.ttf
pyftsubset SofiaSans-400-800.ttf --flavor=woff2 --output-file=SofiaSans.woff2 \
  --layout-features=kern,liga,tnum,case,ccmp,locl,mark \
  --unicodes=U+0020-007E,U+00A0-017F,U+2010-2015,U+2018-201E,U+2022,U+2026,U+20AC,U+2212
```

A letter that is not in the file has the typeface of the device.
