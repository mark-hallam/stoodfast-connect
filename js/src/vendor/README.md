# Vendored code

`decimal.mjs` is decimal.js 10.6.0 (arbitrary-precision decimal arithmetic, by Michael Mclaughlin, MIT Licence):
the file `decimal.mjs` of the npm package `decimal.js@10.6.0` with one change: the author's e-mail address is removed from the comment at the top of the file (this repository carries no e-mail addresses; the copyright line and the licence are kept). No code is changed. `decimal.d.mts` is its `decimal.d.ts`.
`decimal.LICENCE.md` is its licence.

It is kept here, and not installed as a dependency, so that the package has nothing to install and what runs is
exactly the file that was reviewed. `python scripts/check_vendor.py` checks the files against the SHA-256 values
below, and with `--registry` against the npm registry's copy.

| File | SHA-256 |
| --- | --- |
| decimal.mjs | 0bb1d9ece11d51fc1be4da675fdcc6725473844905e51aa1d31a92d603ae1718 |
| decimal.d.mts | e6cfcf171b5f7ec0cb620eee4669739ad2711597d0ff7fdb79298dfc1118e66a |
| decimal.LICENCE.md | 3108b546bcff5d346923a82f48b2d252ca722f9088076db6d145f6b67757ad6c |

npm tarball: `decimal.js-10.6.0.tgz`, integrity
`sha512-YpgQiITW3JXGntzdUmyUR1V812Hn8T1YVXhCu+wO3OpS4eU9l4YdD3qjyiKdV6mvV29zapkMeD390UVEf2lkUg==`.

To move to a newer release: read its changes, replace the three files from the npm package, update this table and
the version named in `src/wide.ts` and the NOTICE files, and run the tests (`test/wide.test.ts` compares every
function with mpmath at 40 digits).
