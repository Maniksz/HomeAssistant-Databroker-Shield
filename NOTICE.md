# Notice

databroker-shield downloads its list of data brokers at runtime from
[gary23w/f-ck_data_brokers](https://github.com/gary23w/f-ck_data_brokers),
published under the MIT licence. The test fixtures in
`databroker_shield/tests/fixtures/upstream/` are copies of that project's files
`brokers.json`, `more_brokers.json` and `laws.py`. The law table `laws.py` is
read at runtime as data only; its code is never run.

The upstream list credits its sources as follows:

> Official registries: California Privacy Protection Agency data broker registry; Oregon Division of Financial Regulation data broker registry; Texas Secretary of State data broker registry.
> Additional sources: reviewed international broker reports and platforms checked against their own pages.
