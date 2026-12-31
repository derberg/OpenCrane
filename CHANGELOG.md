# Changelog

## [0.47.0](https://github.com/derberg/OpenCrane/compare/v0.46.1...v0.47.0) (2026-12-31)


### ⚠ BREAKING CHANGES

* when your documentation has Kubernetes CRDs, run `opencrane embed` and then `opencrane index` after the upgrade. The first command embeds all chunks again, and the second one rebuilds the collection. Searches fail until the rebuild finishes. You do not need to change your configuration.

### Features

* put the field name in words in the search text of CRD chunks ([#160](https://github.com/derberg/OpenCrane/issues/160)) ([5bf9020](https://github.com/derberg/OpenCrane/commit/5bf902085f450012a5d90280c5f10cf0fdf59a81))

## [0.46.1](https://github.com/derberg/OpenCrane/compare/v0.46.0...v0.46.1) (2026-12-30)


### Bug Fixes

* let several stdio servers search one Milvus Lite index ([#158](https://github.com/derberg/OpenCrane/issues/158)) ([6912f02](https://github.com/derberg/OpenCrane/commit/6912f029f0eb1efb47347084e24941ea710ae937))

## [0.46.0](https://github.com/derberg/OpenCrane/compare/v0.45.0...v0.46.0) (2026-12-30)


### ⚠ BREAKING CHANGES

* when your documentation has YAML examples, or text after a code block or a list, run `opencrane embed` and then `opencrane index` after the upgrade. The first command embeds all chunks again, and the second one rebuilds the collection. Searches fail until the rebuild finishes. You do not need to change your configuration.
* `opencrane fetch` no longer fetches the auto-discovered copy of a repository when an entry with `manual: true` or `local: true` points to that repository or has its name as the path key. The old entry and its files stay, but the fetch does not update them. To keep fetching the `docs` directory of that repository, set `manual: true` on the old entry in `.opencrane/config.yaml`. For the repository that you run the fetch in, use an entry with `local: true` instead. To remove the old content, delete the entry and its directories in `.opencrane/sources/` and `.opencrane/llmstxt/`.
* when your documentation has Kubernetes CRDs, run `opencrane embed` and then `opencrane index` after the upgrade. The first command embeds all chunks again, and the second one rebuilds the collection. Searches fail until the rebuild finishes. You do not need to change your configuration.

### Features

* put the CRD kind in the search text of CRD chunks ([91c3287](https://github.com/derberg/OpenCrane/commit/91c3287a8e0288b8953a5ffb192591a50af68253))
* put the heading path above text chunks without a heading ([#149](https://github.com/derberg/OpenCrane/issues/149)) ([3e14046](https://github.com/derberg/OpenCrane/commit/3e140463de3a25864d2594c237a88695717d8826))


### Bug Fixes

* fetch every manual source when several share a repository ([#152](https://github.com/derberg/OpenCrane/issues/152)) ([f7e8d64](https://github.com/derberg/OpenCrane/commit/f7e8d64ea844a7bdc79e784d5c4fce93bf13f8d5))

## [0.45.0](https://github.com/derberg/OpenCrane/compare/v0.44.0...v0.45.0) (2026-12-29)


### Features

* include project skills in packages built with `opencrane pack` ([#153](https://github.com/derberg/OpenCrane/issues/153)) ([24b7f9f](https://github.com/derberg/OpenCrane/commit/24b7f9fe26ad1445430f09ec532d20db29547604))

## [0.44.0](https://github.com/derberg/OpenCrane/compare/v0.43.0...v0.44.0) (2026-12-28)


### Features

* add an experimental schema viewer for CRD and OpenAPI documents ([#146](https://github.com/derberg/OpenCrane/issues/146)) ([5ed7b93](https://github.com/derberg/OpenCrane/commit/5ed7b937cc227539243d6813e2b4710bad1917bc))
* find spec elements by name in search ([#148](https://github.com/derberg/OpenCrane/issues/148)) ([8c09b0a](https://github.com/derberg/OpenCrane/commit/8c09b0a3f71d6f2b390e48f4ce9de0a3cb055f0f))

## [0.43.0](https://github.com/derberg/OpenCrane/compare/v0.42.1...v0.43.0) (2026-12-28)


### Features

* add built-in AsyncAPI support ([#139](https://github.com/derberg/OpenCrane/issues/139)) ([e9e30fb](https://github.com/derberg/OpenCrane/commit/e9e30fb8007c5fac269068705947196c17bdb2ae))


### Bug Fixes

* keep the text of pages that start with front matter ([#145](https://github.com/derberg/OpenCrane/issues/145)) ([f64004d](https://github.com/derberg/OpenCrane/commit/f64004d9ebaa50542ae0df6d5e5b8bb4606e3006))
* keep YAML blocks whole when they contain an indented code fence ([#140](https://github.com/derberg/OpenCrane/issues/140)) ([6b4b170](https://github.com/derberg/OpenCrane/commit/6b4b170495d15d790a8d744d2691c8a0fd16316a))

## [0.42.1](https://github.com/derberg/OpenCrane/compare/v0.42.0...v0.42.1) (2026-12-28)


### Bug Fixes

* stop the macOS crash when Milvus Lite builds an index ([#141](https://github.com/derberg/OpenCrane/issues/141)) ([ecd0359](https://github.com/derberg/OpenCrane/commit/ecd0359a75d173b16ef1219b3374d48fd39de6bd))

## [0.42.0](https://github.com/derberg/OpenCrane/compare/v0.41.0...v0.42.0) (2026-12-24)


### ⚠ BREAKING CHANGES

* `search_docs` and the lookup tools return an `isError` result when a Milvus query fails, where they returned an empty or not-found result before. Handle the error in your client. To search during a Milvus outage, use the `keyword` search mode. `MilvusService.search` no longer takes `raise_on_error`, because it always raises.

### Bug Fixes

* return an error instead of empty results when a Milvus query fails ([#137](https://github.com/derberg/OpenCrane/issues/137)) ([284dcc0](https://github.com/derberg/OpenCrane/commit/284dcc09addda5670dcb9eb275dd0261bc16b652))

## [0.41.0](https://github.com/derberg/OpenCrane/compare/v0.40.0...v0.41.0) (2026-12-24)


### Features

* add a similarity cutoff to search_docs ([#136](https://github.com/derberg/OpenCrane/issues/136)) ([5a972e1](https://github.com/derberg/OpenCrane/commit/5a972e18c9c224eb2a53157c6539e5a85f8ba87c))
* serve project skills through the MCP Skills extension ([#135](https://github.com/derberg/OpenCrane/issues/135)) ([5476949](https://github.com/derberg/OpenCrane/commit/54769493d55d8826deca4f3ae8bc46cf93e2474f))


### Bug Fixes

* tell eval users to run index when the collection is missing ([#133](https://github.com/derberg/OpenCrane/issues/133)) ([bd61c5a](https://github.com/derberg/OpenCrane/commit/bd61c5afbbd99bf08b3cd8837548052065a78ce6))

## [0.40.0](https://github.com/derberg/OpenCrane/compare/v0.39.0...v0.40.0) (2026-12-24)


### ⚠ BREAKING CHANGES

* OpenCrane requires `mcp` 2.4.1 or a later 2.4 release, and no longer works with 1.x. If your project pins an older `mcp`, remove the pin. If your extensions import from `mcp`, update them with the [SDK migration guide](https://github.com/modelcontextprotocol/python-sdk/blob/v2.4.1/docs/migration.md): `mcp.server.fastmcp` is gone, and the fields of MCP types have snake_case names in Python, for example `mime_type` instead of `mimeType`. If `PUBLIC_URL` has no path, the OAuth metadata now gives it without a trailing slash. If your identity provider copies that value into the `aud` claim, remove the trailing slash from `oidc.audience`, or list both values. You do not have to rebuild the index.

### Features

* move both MCP transports to MCP SDK v2 and the 2026-07-28 specification ([#131](https://github.com/derberg/OpenCrane/issues/131)) ([62169f4](https://github.com/derberg/OpenCrane/commit/62169f4a89c433c95fa91db8a7e62b2bbcad4fd1))
* return `search_docs` results as `structuredContent` next to the text ([62169f4](https://github.com/derberg/OpenCrane/commit/62169f4a89c433c95fa91db8a7e62b2bbcad4fd1))

## [0.39.0](https://github.com/derberg/OpenCrane/compare/v0.38.0...v0.39.0) (2026-12-24)


### Features

* add `opencrane eval` to score retrieval quality ([#128](https://github.com/derberg/OpenCrane/issues/128)) ([a74728e](https://github.com/derberg/OpenCrane/commit/a74728e40934902eb43f872862e5ee856518e57b))
* send MCP server instructions, tool annotations and isError ([#126](https://github.com/derberg/OpenCrane/issues/126)) ([4a54aa2](https://github.com/derberg/OpenCrane/commit/4a54aa2d003060b2048693f49fb028e6b1234b0b))


### Bug Fixes

* fail the health check when chunks.json is missing ([#127](https://github.com/derberg/OpenCrane/issues/127)) ([4dd2c11](https://github.com/derberg/OpenCrane/commit/4dd2c11803cb1babb779b9facd65f755f8704212))
* stop index logging gRPC errors on Milvus Lite ([#130](https://github.com/derberg/OpenCrane/issues/130)) ([0247938](https://github.com/derberg/OpenCrane/commit/024793858aecd4ea24aaa23575fd421d6d4ac966))

## [0.38.0](https://github.com/derberg/OpenCrane/compare/v0.37.2...v0.38.0) (2026-12-23)


### ⚠ BREAKING CHANGES

* Milvus Lite 3 cannot open a database that Milvus Lite 2 wrote, so OpenCrane stops with an error on an old database. Delete `.opencrane/milvus.db` and run `opencrane index` to rebuild it. `milvus.db` is now a directory instead of a single file, so update any script or Dockerfile that copies it as a file. A server built with `opencrane pack` holds a Milvus Lite 2 database but allows newer OpenCrane releases, so a new install of that package stops working. Run `opencrane index`, then `opencrane pack` with a higher `--version`, and publish the package again.

### Features

* upgrade to pymilvus 3 and milvus-lite 3 ([#124](https://github.com/derberg/OpenCrane/issues/124)) ([eb99b91](https://github.com/derberg/OpenCrane/commit/eb99b911a44a0868267ccf1d7266a34bf7140763))

## [0.37.2](https://github.com/derberg/OpenCrane/compare/v0.37.1...v0.37.2) (2026-12-14)


### Bug Fixes

* return the YAML blocks of a section from get_section ([#121](https://github.com/derberg/OpenCrane/issues/121)) ([36bd875](https://github.com/derberg/OpenCrane/commit/36bd87597b41c939d00fe75c1a4b9fb9dcf2f245))

## [0.37.1](https://github.com/derberg/OpenCrane/compare/v0.37.0...v0.37.1) (2026-12-11)


### Bug Fixes

* return the code blocks of a section from get_section ([#118](https://github.com/derberg/OpenCrane/issues/118)) ([3dc74fc](https://github.com/derberg/OpenCrane/commit/3dc74fce550b4d4e27ed530acfb2f5e204e4833c))

## [0.37.0](https://github.com/derberg/OpenCrane/compare/v0.36.0...v0.37.0) (2026-12-09)


### Features

* list only the caller's sources and answer denied searches with an access note ([#115](https://github.com/derberg/OpenCrane/issues/115)) ([4b9b045](https://github.com/derberg/OpenCrane/commit/4b9b045839f92988704c0cef1b0e474f288c567d))

## [0.36.0](https://github.com/derberg/OpenCrane/compare/v0.35.0...v0.36.0) (2026-11-06)


### Features

* index a local Starlight docs folder with .mdx pages, Markdown preprocessors, and trailing-slash URLs ([#113](https://github.com/derberg/OpenCrane/issues/113)) ([7178364](https://github.com/derberg/OpenCrane/commit/7178364a6cfe836ed9d2f8dccdd6582ebb6eb2fa))

## [0.35.0](https://github.com/derberg/OpenCrane/compare/v0.34.4...v0.35.0) (2026-10-27)


### ⚠ BREAKING CHANGES

* let chunking strategies own content blocks by tag, and give list items and code chunks their lead-in ([#112](https://github.com/derberg/OpenCrane/issues/112))

### Features

* let chunking strategies own content blocks by tag, and give list items and code chunks their lead-in ([#112](https://github.com/derberg/OpenCrane/issues/112)) ([63eaaa1](https://github.com/derberg/OpenCrane/commit/63eaaa16eb572a4ae262e65191e2bbfa3face8ed))


### Documentation

* describe how the list chunker handles nested items and the prose around a list ([#110](https://github.com/derberg/OpenCrane/issues/110)) ([4ba6c31](https://github.com/derberg/OpenCrane/commit/4ba6c317ef72fa506a9a90d7e3b952a76106495d))

## [0.34.4](https://github.com/derberg/OpenCrane/compare/v0.34.3...v0.34.4) (2026-10-20)


### Bug Fixes

* serialize query encoding so concurrent searches cannot corrupt the model ([#108](https://github.com/derberg/OpenCrane/issues/108)) ([449c351](https://github.com/derberg/OpenCrane/commit/449c3516ab83f14d2728da0e239ab3c0cdae0626))

## [0.34.3](https://github.com/derberg/OpenCrane/compare/v0.34.2...v0.34.3) (2026-10-20)


### Bug Fixes

* return the lists and tables of a section from get_section ([#106](https://github.com/derberg/OpenCrane/issues/106)) ([67c683f](https://github.com/derberg/OpenCrane/commit/67c683f1674b17bd2478bf2d1ccd54b9509c71aa))

## [0.34.2](https://github.com/derberg/OpenCrane/compare/v0.34.1...v0.34.2) (2026-10-20)


### Bug Fixes

* show the source of grouped list and table results ([#104](https://github.com/derberg/OpenCrane/issues/104)) ([fe552f6](https://github.com/derberg/OpenCrane/commit/fe552f6c534d37ad8660ec61c65be007dfde38d9))

## [0.34.1](https://github.com/derberg/OpenCrane/compare/v0.34.0...v0.34.1) (2026-10-19)


### Documentation

* explain how the 0.34 prompt default changes search after an upgrade ([#102](https://github.com/derberg/OpenCrane/issues/102)) ([64fb89d](https://github.com/derberg/OpenCrane/commit/64fb89dc70c83e475e3f238a535209b06599ac12))

## [0.34.0](https://github.com/derberg/OpenCrane/compare/v0.33.1...v0.34.0) (2026-10-19)


### Features

* make embedding and reranker encoder settings configurable ([#94](https://github.com/derberg/OpenCrane/issues/94)) ([5ce2ead](https://github.com/derberg/OpenCrane/commit/5ce2eadcb2228011402c554334c6bd10367a975b))
* record the embedding model and prompts in the index and serve with them ([#96](https://github.com/derberg/OpenCrane/issues/96)) ([ff3d873](https://github.com/derberg/OpenCrane/commit/ff3d873f4a63bbe6ddaaef713b802d148a843fd9))
* take the container image's embedding model from embeddings.json ([#97](https://github.com/derberg/OpenCrane/issues/97)) ([2662284](https://github.com/derberg/OpenCrane/commit/26622845933c6e18648493240440fb9670072b55))
* use the embedding model's own prompts when none are configured ([#95](https://github.com/derberg/OpenCrane/issues/95)) ([0ab5d0e](https://github.com/derberg/OpenCrane/commit/0ab5d0e25d58842748a0aa86877f8727c1b8673e))


### Bug Fixes

* apply EMBEDDING_DTYPE to every model and harden the container build ([#100](https://github.com/derberg/OpenCrane/issues/100)) ([f980c11](https://github.com/derberg/OpenCrane/commit/f980c11fdfbbcce2222169c1afe6e9531925616a))
* check embedding settings at HTTP startup and keep older indexes on their prompts ([#101](https://github.com/derberg/OpenCrane/issues/101)) ([ea0df76](https://github.com/derberg/OpenCrane/commit/ea0df76c7e90057319c79d740b96f3534bc24ce5))

## [0.33.1](https://github.com/derberg/OpenCrane/compare/v0.33.0...v0.33.1) (2026-10-14)


### Bug Fixes

* keep stdio search working when config.yaml cannot be parsed ([#90](https://github.com/derberg/OpenCrane/issues/90)) ([2b579eb](https://github.com/derberg/OpenCrane/commit/2b579eb782f7dc710b116de840145e9333f3d4db))
* leave OpenCrane output and tool dirs out of the ignored-file fingerprint ([#91](https://github.com/derberg/OpenCrane/issues/91)) ([44abf8f](https://github.com/derberg/OpenCrane/commit/44abf8f916478396ebae6b3b254f6c0e174bff00))

## [0.33.0](https://github.com/derberg/OpenCrane/compare/v0.32.0...v0.33.0) (2026-10-13)


### Features

* add a LOG_LEVEL variable for all commands ([#82](https://github.com/derberg/OpenCrane/issues/82)) ([c884e4d](https://github.com/derberg/OpenCrane/commit/c884e4db7babf5e4139bea690d1d2349d13a189b))
* configurable hybrid candidate pool and optional reciprocal rank fusion ([#53](https://github.com/derberg/OpenCrane/issues/53)) ([7365b21](https://github.com/derberg/OpenCrane/commit/7365b2103373cec2b0fed6f57803301dcd08ad67))
* configurable prose heading depth, chunk size cap and heading-only sections ([#56](https://github.com/derberg/OpenCrane/issues/56)) ([47ec9ab](https://github.com/derberg/OpenCrane/commit/47ec9ab961642c424b20e50cd785321676e4480f))
* configurable query and document prompts for embedding models ([#54](https://github.com/derberg/OpenCrane/issues/54)) ([b06a9e3](https://github.com/derberg/OpenCrane/commit/b06a9e331630eb46605d2d57852913ab1f36ce9f))
* extra_tools extension point for registering custom MCP tools ([#55](https://github.com/derberg/OpenCrane/issues/55)) ([7df8729](https://github.com/derberg/OpenCrane/commit/7df8729e4d19fba722510ffbb60f5e1c3656f9f6))
* heading path, clause id and neighbour links for prose chunks, plus get_section tool ([#59](https://github.com/derberg/OpenCrane/issues/59)) ([0b627a0](https://github.com/derberg/OpenCrane/commit/0b627a0274c1c094a5d22aeaf34339118e2230f4))
* let custom strategies and walkers emit their own chunk_type ([#83](https://github.com/derberg/OpenCrane/issues/83)) ([3496354](https://github.com/derberg/OpenCrane/commit/34963549791b402d0fa8a928619b0e75ad03c1c4))
* optional identifier-aware BM25 tokenizer ([#52](https://github.com/derberg/OpenCrane/issues/52)) ([e47cd8b](https://github.com/derberg/OpenCrane/commit/e47cd8b1ab173eb05721852866e0bd77eedbedd9))
* optional reranker stage with a cross-encoder reference implementation ([#58](https://github.com/derberg/OpenCrane/issues/58)) ([6ef5dac](https://github.com/derberg/OpenCrane/commit/6ef5dacfd29faf8fc26371c4d6adc6d8a86a9c46))


### Bug Fixes

* apply the source policy to get_yaml_definition and the member tools ([#76](https://github.com/derberg/OpenCrane/issues/76)) ([be8fa05](https://github.com/derberg/OpenCrane/commit/be8fa058c126e962ef17e345ef9b62cb3fd83842))
* build the BM25 index once instead of on every query ([#51](https://github.com/derberg/OpenCrane/issues/51)) ([e9fd740](https://github.com/derberg/OpenCrane/commit/e9fd7408a6a10e8fcf76a210560d18244dde37c1))
* chunk prose around lists as prose and keep continuation lines of list items ([#73](https://github.com/derberg/OpenCrane/issues/73)) ([f855ed6](https://github.com/derberg/OpenCrane/commit/f855ed6d9b26fe16d7155bc5df95bc0594af77ef))
* claim fenced blocks in the YAML strategy by their fence language ([#77](https://github.com/derberg/OpenCrane/issues/77)) ([a42965d](https://github.com/derberg/OpenCrane/commit/a42965d90805c31ea4702916f403ae03131f04a8))
* correct init, compose and CLI help errors ([#66](https://github.com/derberg/OpenCrane/issues/66)) ([55aaa68](https://github.com/derberg/OpenCrane/commit/55aaa68d963f16caf3395cdea070a970380bf88d))
* fail closed on auth misconfiguration ([#85](https://github.com/derberg/OpenCrane/issues/85)) ([a80b52b](https://github.com/derberg/OpenCrane/commit/a80b52b2a6cb6f369bbe7d8daa8ea8b0294e5f44))
* include llmstxt sources in the combined bundle with one sources dir ([#67](https://github.com/derberg/OpenCrane/issues/67)) ([b9114d4](https://github.com/derberg/OpenCrane/commit/b9114d4bd31ab26b0c8c6e522459cb284f6b0bb0))
* keep breadcrumbs after code fences and code blocks inside list items ([#80](https://github.com/derberg/OpenCrane/issues/80)) ([110ec97](https://github.com/derberg/OpenCrane/commit/110ec97bd4b6915eb17edce8f5b5dc6a29c40e7d))
* keep page URLs and detect ignored-file changes in llms --sources-dir ([#86](https://github.com/derberg/OpenCrane/issues/86)) ([df999a2](https://github.com/derberg/OpenCrane/commit/df999a20cdec2ca9b0247a6b8c9131efded4b81f))
* keep prose next to &lt;Tabs&gt; blocks ([#69](https://github.com/derberg/OpenCrane/issues/69)) ([c3e575a](https://github.com/derberg/OpenCrane/commit/c3e575a341d8bd2af6df2f65bae3b1c82533d26c))
* keep the text inside &lt;Tabs&gt; blocks with code ([#78](https://github.com/derberg/OpenCrane/issues/78)) ([97be2c3](https://github.com/derberg/OpenCrane/commit/97be2c3699968537e4b5a1ee2fb5c10427bdb233))
* keep user-set keys of manual sources when fetch rewrites config.yaml ([#64](https://github.com/derberg/OpenCrane/issues/64)) ([f690a94](https://github.com/derberg/OpenCrane/commit/f690a94411543bc172fc51da5272cbae2a928896))
* let embed skip when the chunks file is unchanged ([#63](https://github.com/derberg/OpenCrane/issues/63)) ([ca69b82](https://github.com/derberg/OpenCrane/commit/ca69b82dbe149fd0cdc4b1bc79f4e76a461ba6ec))
* link page URLs to the Git ref the fetch read ([#84](https://github.com/derberg/OpenCrane/issues/84)) ([1d0a16f](https://github.com/derberg/OpenCrane/commit/1d0a16f3a3b603cd648fd69b439ec6548234398a))
* make list_id unique per page ([#72](https://github.com/derberg/OpenCrane/issues/72)) ([f9cbd21](https://github.com/derberg/OpenCrane/commit/f9cbd2134fb47b4e10dd7d18bafc431151084315))
* make pytest read pytest.ini ([#71](https://github.com/derberg/OpenCrane/issues/71)) ([ef27470](https://github.com/derberg/OpenCrane/commit/ef274704ec3390f61cf2d2b0b01e4a01dcf6e1b3))
* pass build file paths to index and select Milvus server mode from MILVUS_HOST ([#74](https://github.com/derberg/OpenCrane/issues/74)) ([6a7ab9c](https://github.com/derberg/OpenCrane/commit/6a7ab9c71a539a2ecd17beda61b3a65358a58cb6))
* podman build command, init --extensions, schema tool duplicates, and undocumented metadata ([#79](https://github.com/derberg/OpenCrane/issues/79)) ([d1df4c4](https://github.com/derberg/OpenCrane/commit/d1df4c4ec91151f2873b60a1c6a6701e03520a70))
* reserve the get_section tool name for extra tools ([#61](https://github.com/derberg/OpenCrane/issues/61)) ([d84e2eb](https://github.com/derberg/OpenCrane/commit/d84e2eb3bb84ff0543c67bb5992ad9ffa9297405))
* stop filter injection through search_docs parameters ([#87](https://github.com/derberg/OpenCrane/issues/87)) ([8708f75](https://github.com/derberg/OpenCrane/commit/8708f7518461785b66151857b7a628cfc0c70173))
* table cell pipes and per-version CRD paths ([#70](https://github.com/derberg/OpenCrane/issues/70)) ([a90a587](https://github.com/derberg/OpenCrane/commit/a90a587b9a5397a4fd4cdb19aa1275ce5d70cabf))
* take the vector dimension from the embedding model instead of hard-coding 768 ([#57](https://github.com/derberg/OpenCrane/issues/57)) ([1708fe5](https://github.com/derberg/OpenCrane/commit/1708fe5fc5446d9317be0f50eea41c69b1b53b0c))
* truncate Milvus VARCHAR fields by UTF-8 bytes within schema limits ([#65](https://github.com/derberg/OpenCrane/issues/65)) ([616eae0](https://github.com/derberg/OpenCrane/commit/616eae0c88fb3e626533a820280b8df53fdf4ece))


### Documentation

* apply the writing guidelines to the documentation ([#50](https://github.com/derberg/OpenCrane/issues/50)) ([e2ae8f5](https://github.com/derberg/OpenCrane/commit/e2ae8f505696c5fcdb60d88883d922e4f1a796c4))
* correct every doc against the code and cut repetition ([#62](https://github.com/derberg/OpenCrane/issues/62)) ([d3def04](https://github.com/derberg/OpenCrane/commit/d3def04c3b22205e255b54f5f2b572860ca743ea))
* describe the fixed embed skip, fetch field handling and reserved tool names ([#88](https://github.com/derberg/OpenCrane/issues/88)) ([0b53e76](https://github.com/derberg/OpenCrane/commit/0b53e76fd522a30052891a629dc47af0c0ea2c93))
* make the packaged metadata schema the single source ([#81](https://github.com/derberg/OpenCrane/issues/81)) ([7b4df6b](https://github.com/derberg/OpenCrane/commit/7b4df6b600eb900e78d54d4fe7ce06720ae6b79e))

## [0.32.0](https://github.com/derberg/OpenCrane/compare/v0.31.0...v0.32.0) (2026-09-15)


### Features

* advertise scopes in protected-resource metadata ([#47](https://github.com/derberg/OpenCrane/issues/47)) ([4b18ae7](https://github.com/derberg/OpenCrane/commit/4b18ae7b42cf525047042e4e6a614512a1cb5944))

## [0.31.0](https://github.com/derberg/OpenCrane/compare/v0.30.3...v0.31.0) (2026-09-14)


### Features

* automate releases with release-please ([#45](https://github.com/derberg/OpenCrane/issues/45)) ([418ae55](https://github.com/derberg/OpenCrane/commit/418ae55d912e49c3216e4e711cac419b02c3356b))
