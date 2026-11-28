The Varnish checks read Varnish access logs from an Elasticsearch instance with ES|QL (use the esql tool), the Varnish exporter's metrics from a Prometheus instance (use the promql tool), or both.

The logs carry one document per request. These fields are required; without them the checks read nothing and raise a card that names the missing ones:
- varnish.method.keyword: the request method, such as GET.
- varnish.cache_status.keyword: hit for a cache hit; any other value counts as a miss.
- varnish.path.keyword: the request path without its query string.

These fields are optional; without them the path list is still read, and only the hints that need them are left out:
- varnish.query_string: the query string, when the request had one.
- varnish.query_params._rsc.keyword: the _rsc query value of Next.js RSC requests, when there is one.
- varnish.response_code.keyword: the status code the client got, such as 200.

What the scheduled checks read, so you can reproduce a card:
- Hit ratio (varnish): the share of GET requests with a cache status that hit the cache in the last 60 minutes, against the same hour one day and one week earlier. A card opens when the share falls below the drop share of both earlier hours. It names up to three paths that missed most in the last hour.
- Cache candidates (varnish-cache): once a day, the paths with the most misses in the last 24 hours, each with a hint why it misses: a personal flow, non-200 answers, a static file, RSC requests, unique query values, or a page the VCL does not cache.

Log query tips:
- Filter on varnish.method.keyword == "GET" and varnish.cache_status.keyword IS NOT NULL, as the checks do.
- Count misses with CASE(varnish.cache_status.keyword == "hit", 0, 1) and group with STATS ... BY path = varnish.path.keyword.
- Bound every query with a @timestamp condition, such as WHERE @timestamp >= NOW() - 1 hour.

Metrics come from prometheus_varnish_exporter. These are the names it exports; the job and instance labels name one Varnish server:
- varnish_up: 1 when the exporter read Varnish, 0 when not. varnish_backend_up (labels backend, server): 1 when the latest health probe passed; a backend with no probe reads 0.
- varnish_main_cache_hit, varnish_main_cache_miss, varnish_main_cache_hitpass: lookup counters. The hit ratio is hit / (hit + miss + hitpass), without the GET filter of the logs.
- varnish_main_backend_fail, varnish_main_threads_failed, varnish_main_threads_limited, varnish_main_n_lru_nuked: counters; use rate(...[30m]) * 60 for a rate a minute.
- varnish_main_sessions with type="drop", "dropped" or "fail": sessions Varnish lost (the exporter folds the sess_* counters into this one name).

Metric reads of the scheduled checks:
- Hit ratio (varnish): with no Elasticsearch instance chosen, increase() of the three counters over 1h, against the same hour 1 and 7 days earlier. With both chosen, the logs decide it.
- Exporter health (varnish-health, every 30 min): one card per signal and exporter instance, types varnish-down, varnish-backend, varnish-backend-fail, varnish-sessions, varnish-threads and varnish-lru.
- Cache candidates (varnish-cache) always need the logs.
