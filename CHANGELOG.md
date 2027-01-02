# Changelog

## Unreleased (2027-01-01)

### Features

* align band defaults with the Patreon Advanced-portfolio guide: 2.0 sigma, configurable tolerance fraction (50% default)
* implement best/worst momentum rebalancing and most over/underweight fallback
* add momentum scoring (1/3/6/9/12-month average or 6-month)
* add tactical timing rules: real-rate, credit-spread, VIX/ATH state machine with daily VIX high/low and buy-step ladder
* support excluding an asset (long-vol sleeve) from rebalancing while keeping it in capital/leverage
* support drawdown-driven leverage targets with configurable buffer
* add read-only web dashboard (`rebalance-web`) with overview, holdings, leverage, timing, rebalance preview, and diagnostics
* add background snapshot refresh on market days and Pushover/Apprise notification support
* add persistent notification dedup/cooldown state
* add `rebalance-doctor` diagnostics command with JSON and Nordnet CSV audit
* notify leverage-only actions and pass post-trade leverage to trigger notifications
* add Jupiter GEAR volatility (4.8% annualized from full yfinance history 2024-03-04..2026-12-30)
* add UIQK and Jupiter GEAR to the monitored portfolio config; update target allocation to current model

### Bug Fixes

* fix band rebalance residual allocator recycling proceeds into the triggering asset
* fix underweight band triggers becoming infeasible when other assets are locked
* sell upper-triggered assets to tolerance band, not just inside the band edge
* allow selected best/worst counterparties to trade while freezing unselected non-triggered assets
* fix BH Macro Plus eligibility and extended lending cap handling
* fix stale fallback weighted lending value and leverage defaults (1.41x, 11% drawdown threshold)
* apply FX conversion cost to cash consolidation
* handle GBX/GBp subunit currencies

## [0.10.0](https://github.com/kallegrens/rebalance/compare/v0.9.1...v0.10.0) (2027-01-02)


### Features

* add timing indicator history charts and local refresh toggle ([cf008c8](https://github.com/kallegrens/rebalance/commit/cf008c88095aef9de75f9993b8abf0b4c31cc6ae))

## [0.9.1](https://github.com/kallegrens/rebalance/compare/v0.9.0...v0.9.1) (2027-01-02)


### Bug Fixes

* reorder holdings columns and add metric tooltips ([8a812af](https://github.com/kallegrens/rebalance/commit/8a812af03af7933e52a819dfe4e41e7a9f21ebe9))

## [0.9.0](https://github.com/kallegrens/rebalance/compare/v0.8.2...v0.9.0) (2027-01-02)


### Features

* group rebalance preview and explain effective targets ([c6e2809](https://github.com/kallegrens/rebalance/commit/c6e2809170dc887f33c3161c37b6414977d0de7f))

## [0.8.2](https://github.com/kallegrens/rebalance/compare/v0.8.1...v0.8.2) (2027-01-02)


### Bug Fixes

* do not warn for intentionally non-discount holdings ([b28aac0](https://github.com/kallegrens/rebalance/commit/b28aac0e261bbbc50a81b164450273dccb218196))

## [0.8.1](https://github.com/kallegrens/rebalance/compare/v0.8.0...v0.8.1) (2027-01-02)


### Bug Fixes

* only refresh web snapshot during market hours ([da7d50a](https://github.com/kallegrens/rebalance/commit/da7d50acb563f0c3d73a6b9db0aaa4c5a7b5e763))

## [0.8.0](https://github.com/kallegrens/rebalance/compare/v0.7.0...v0.8.0) (2027-01-02)


### Features

* add read-only web dashboard ([7beab7f](https://github.com/kallegrens/rebalance/commit/7beab7fe7b00c08e88eb5e19d7ef99428232b6c7))

## [0.7.0](https://github.com/kallegrens/rebalance/compare/v0.6.0...v0.7.0) (2027-01-01)


### Features

* support excluded rebalancing assets, timing ladder, and drawdown leverage ([1f6c4a0](https://github.com/kallegrens/rebalance/commit/1f6c4a062105bfe33f6219818bce7e9f0723b62f))


### Documentation

* document exclusion, timing ladder, and drawdown leverage ([ab989dc](https://github.com/kallegrens/rebalance/commit/ab989dc1be6466fe52921e5f72f8b9809a5ce226))

## [0.6.0](https://github.com/kallegrens/rebalance/compare/v0.5.2...v0.6.0) (2027-01-01)


### Features

* add rebalance-doctor diagnostics command ([39339df](https://github.com/kallegrens/rebalance/commit/39339df59ad98268f29e954ad2260ef66e207e14))
* align monitor and rebalancing with advanced portfolio guide ([1fb46a7](https://github.com/kallegrens/rebalance/commit/1fb46a7087eebcf69db4d7ad77e203494d777a8f))


### Documentation

* document guide alignment and diagnostics ([b7daba4](https://github.com/kallegrens/rebalance/commit/b7daba441bd9b4ae6d3cdc12aa2736ff712d31b8))

## [0.5.2](https://github.com/kallegrens/rebalance/compare/v0.5.1...v0.5.2) (2026-07-01)


### Bug Fixes

* awaken release-please ([3c74a0b](https://github.com/kallegrens/rebalance/commit/3c74a0b7ed4876251377f0617b544be9a59e4b43))
* awaken release-please ([279dc3f](https://github.com/kallegrens/rebalance/commit/279dc3f8fc1d858d8e7292c37bcba8dce5316d28))
* **ci:** remove python 3.11 from test matrix ([034d5e0](https://github.com/kallegrens/rebalance/commit/034d5e0a0fd7ec6be58cdf8337848aed85ef29a0))
* **deps:** update python dependencies ([fc718f1](https://github.com/kallegrens/rebalance/commit/fc718f1363334d7e42a88da4fbd443448c4a1ec8))
* **deps:** update python dependencies ([61f85af](https://github.com/kallegrens/rebalance/commit/61f85af2fb0a61df84e068aa28a42f88aafc737d))
* **notifications:** improve apprise smtp rendering ([56a3d90](https://github.com/kallegrens/rebalance/commit/56a3d907ffd3741ac82abb2c8b8b8fd6e8b1a6cb))
* treat GBP and GBp differently ([693804a](https://github.com/kallegrens/rebalance/commit/693804af40411538f3710f8d523f697f9e7d36e0))

## [0.5.1](https://github.com/kallegrens/rebalance/compare/v0.5.0...v0.5.1) (2026-05-24)


### Bug Fixes

* **logging:** improve apprise message and fixed logging warnings ([7de0c7a](https://github.com/kallegrens/rebalance/commit/7de0c7a71f32e23e5e78ee0b30f1261a9b37fa4e))

## [0.5.0](https://github.com/kallegrens/rebalance/compare/v0.4.0...v0.5.0) (2026-05-23)


### Features

* add band-aware monitoring and constrained rebalance planning ([9c432d9](https://github.com/kallegrens/rebalance/commit/9c432d9d3a744a57a34013355baed68533a48da3))
* add nordnet_stockholm courtage profile and asymmetric bands ([4096471](https://github.com/kallegrens/rebalance/commit/409647186cd18b4985a75b0e2831af003e1ad3fd))
* add support for leverage ([5ba6707](https://github.com/kallegrens/rebalance/commit/5ba6707bc0eab10845baf870059683baece86046))
* add support for notifications with apprise ([c1f13f7](https://github.com/kallegrens/rebalance/commit/c1f13f7a81d48e51a632257543c2803789c03386))
* **ci:** add container image build ([451c1b0](https://github.com/kallegrens/rebalance/commit/451c1b032e700c2444ebb3000c1a7d131f96c9b2))
* model Nordnet 0.25% FX conversion cost for non-SEK assets ([9441002](https://github.com/kallegrens/rebalance/commit/944100238197cf506ef55884df86fe270a08489e))
* replace SLSQP solver with MILP (cvxpy+HiGHS) and add fractional asset support ([adf2d1e](https://github.com/kallegrens/rebalance/commit/adf2d1e2222de00b5f47cb0775010331f17c2ab5))


### Bug Fixes

* **deps:** update python dependencies ([4cdc698](https://github.com/kallegrens/rebalance/commit/4cdc6986ab0a2c6e5f6674418bca5c891b0f83f4))
* **deps:** update python dependencies ([4f82e12](https://github.com/kallegrens/rebalance/commit/4f82e1278395eb2e234ab6c327add4eb79792b09))
* **release-please:** also bump the podman command in README ([91bda58](https://github.com/kallegrens/rebalance/commit/91bda583cd3e9aa316bcb3a70db2d3ff61a0135d))
* wake release-please to bump its PR ([76eaf3c](https://github.com/kallegrens/rebalance/commit/76eaf3cf6ff39738d9b18838364662d79ff6f0d4))

## [0.4.0](https://github.com/kallegrens/rebalance/compare/v0.3.1...v0.4.0) (2026-05-09)


### Features

* initial release ([243a06d](https://github.com/kallegrens/rebalance/commit/243a06d3545f5437615dd780af26299e2e4a6363))

## [0.3.1](https://github.com/kallegrens/rebalance/compare/v0.3.0...v0.3.1) (2026-05-09)


### Documentation

* replace README.rst with README.md (RST raw directives rejected by PyPI) ([e7da7e6](https://github.com/kallegrens/rebalance/commit/e7da7e67a8a74f434fdfb74935ba3263970511a8))

## [0.3.0](https://github.com/kallegrens/rebalance/compare/v0.2.0...v0.3.0) (2026-05-09)


### Features

* initial release ([2036616](https://github.com/kallegrens/rebalance/commit/203661664856c7fb233abd3dc578c0ba0cf00ee4))

## [0.2.0](https://github.com/kallegrens/rebalance/compare/v0.1.0...v0.2.0) (2026-05-09)


### Features

* add common_currency field and validator to PortfolioConfig ([fd8299b](https://github.com/kallegrens/rebalance/commit/fd8299b755d5563da59c90daa4dbe28e87c12772))
* add loguru logging with LOG_LEVEL env var and notification stub ([6247747](https://github.com/kallegrens/rebalance/commit/624774751381b81313ae9731f013871a88191446))


### Bug Fixes

* improved table printing ([122fdb3](https://github.com/kallegrens/rebalance/commit/122fdb39de672626aaa2a034534f7885eeb4068f))
* set yfinance session to None ([19956de](https://github.com/kallegrens/rebalance/commit/19956de279be41221f14918a6a8409c2e1e6f8c4))
* switch currency dependency ([197200e](https://github.com/kallegrens/rebalance/commit/197200ea1e841a939bc7b6ac16cd100db79824ae))
* TargetException check ([eac494d](https://github.com/kallegrens/rebalance/commit/eac494d7f0d827b12c0e3d2707a93fbb698ec9e4))


### Reverts

* remove Pipfile ([59f09f3](https://github.com/kallegrens/rebalance/commit/59f09f35b6d47d2ffbdc37be5a937e0ccfa142db))
