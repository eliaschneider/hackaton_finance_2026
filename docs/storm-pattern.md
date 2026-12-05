# Storm pattern test: Western Hub day-ahead minus real-time around cold-weather events

Exploratory. Produced by `python -m analysis.storm_pattern`. Dollars per MWh, daily on-peak average.

## Event days

| day        | event             |   event_day |   da |   rt |   gap |
|:-----------|:------------------|------------:|-----:|-----:|------:|
| 2022-12-23 | Elliott, Dec 2022 |           1 |  148 | 1112 |  -963 |
| 2022-12-24 | Elliott, Dec 2022 |           2 |  178 |  646 |  -468 |
| 2022-12-25 | Elliott, Dec 2022 |           3 |  368 |  106 |   261 |
| 2022-12-26 | Elliott, Dec 2022 |           4 |  268 |  149 |   118 |
| 2024-01-14 | Jan 2024          |           1 |   72 |   48 |    24 |
| 2024-01-15 | Jan 2024          |           2 |  146 |  104 |    42 |
| 2024-01-16 | Jan 2024          |           3 |  146 |  108 |    38 |
| 2024-01-17 | Jan 2024          |           4 |  132 |   85 |    47 |
| 2024-01-18 | Jan 2024          |           5 |   68 |   63 |     5 |
| 2024-01-19 | Jan 2024          |           6 |   60 |   59 |     1 |
| 2024-01-20 | Jan 2024          |           7 |   77 |   78 |    -1 |
| 2024-01-21 | Jan 2024          |           8 |   59 |   65 |    -6 |
| 2024-01-22 | Jan 2024          |           9 |   56 |   53 |     3 |
| 2025-01-18 | Jan 2025          |           1 |   48 |   40 |     8 |
| 2025-01-19 | Jan 2025          |           2 |  109 |   45 |    64 |
| 2025-01-20 | Jan 2025          |           3 |  249 |   94 |   155 |
| 2025-01-21 | Jan 2025          |           4 |  248 |  229 |    19 |
| 2025-01-22 | Jan 2025          |           5 |  172 |  200 |   -28 |
| 2025-01-23 | Jan 2025          |           6 |   64 |  123 |   -59 |
| 2026-01-24 | Fern, Jan 2026    |           1 |  308 |  411 |  -103 |
| 2026-01-25 | Fern, Jan 2026    |           2 |  411 |  516 |  -105 |
| 2026-01-26 | Fern, Jan 2026    |           3 |  639 |  339 |   300 |
| 2026-01-27 | Fern, Jan 2026    |           4 |  890 |  422 |   468 |
| 2026-01-28 | Fern, Jan 2026    |           5 |  565 |  289 |   276 |
| 2026-01-29 | Fern, Jan 2026    |           6 |  349 |  209 |   139 |
| 2026-01-30 | Fern, Jan 2026    |           7 |  324 |  294 |    30 |

## Ordinary winter days in the same months (baseline)

|                                      |   value |
|:-------------------------------------|--------:|
| days                                 |  128    |
| share with day-ahead above real-time |    0.58 |
| mean gap                             |    3.8  |
| median gap                           |    3.3  |

## H1: sell day-ahead from the second day of an event, cost $1 per MWh

|                             |   days |   share profitable |   mean |   median |   total |
|:----------------------------|-------:|-------------------:|-------:|---------:|--------:|
| All four events             |     22 |               0.73 |   58.1 |     33   |    1279 |
| only Elliott, Dec 2022      |      3 |               0.67 |  -30.3 |    117.4 |     -91 |
| only Jan 2024               |      8 |               0.75 |   15.1 |      3.1 |     121 |
| only Jan 2025               |      5 |               0.6  |   29.2 |     18   |     146 |
| only Fern, Jan 2026         |      6 |               0.83 |  183.9 |    206.7 |    1103 |
| without Elliott, Dec 2022   |     19 |               0.74 |   72.1 |     29.1 |    1370 |
| without Jan 2024            |     14 |               0.71 |   82.7 |     90.1 |    1158 |
| without Jan 2025            |     17 |               0.76 |   66.7 |     36.8 |    1133 |
| without Fern, Jan 2026      |     16 |               0.69 |   11   |     11   |     176 |
| without the single best day |     21 |               0.71 |   38.7 |     29.1 |     812 |

## H1: sell day-ahead from the second day of an event, cost $3 per MWh

|                             |   days |   share profitable |   mean |   median |   total |
|:----------------------------|-------:|-------------------:|-------:|---------:|--------:|
| All four events             |     22 |               0.68 |   56.1 |     31   |    1235 |
| only Elliott, Dec 2022      |      3 |               0.67 |  -32.3 |    115.4 |     -97 |
| only Jan 2024               |      8 |               0.62 |   13.1 |      1.1 |     105 |
| only Jan 2025               |      5 |               0.6  |   27.2 |     16   |     136 |
| only Fern, Jan 2026         |      6 |               0.83 |  181.9 |    204.7 |    1091 |
| without Elliott, Dec 2022   |     19 |               0.68 |   70.1 |     27.1 |    1332 |
| without Jan 2024            |     14 |               0.71 |   80.7 |     88.1 |    1130 |
| without Jan 2025            |     17 |               0.71 |   64.7 |     34.8 |    1099 |
| without Fern, Jan 2026      |     16 |               0.62 |    9   |      9   |     144 |
| without the single best day |     21 |               0.67 |   36.7 |     27.1 |     770 |

## H2: buy day-ahead on the first day of an event, cost $1 per MWh

|                             |   days |   share profitable |   mean |   median |   total |
|:----------------------------|-------:|-------------------:|-------:|---------:|--------:|
| All four events             |      4 |               0.5  |  257.5 |     46.3 |    1030 |
| only Elliott, Dec 2022      |      1 |               1    |  962.4 |    962.4 |     962 |
| only Jan 2024               |      1 |               0    |  -25.1 |    -25.1 |     -25 |
| only Jan 2025               |      1 |               0    |   -8.9 |     -8.9 |      -9 |
| only Fern, Jan 2026         |      1 |               1    |  101.6 |    101.6 |     102 |
| without Elliott, Dec 2022   |      3 |               0.33 |   22.5 |     -8.9 |      68 |
| without Jan 2024            |      3 |               0.67 |  351.7 |    101.6 |    1055 |
| without Jan 2025            |      3 |               0.67 |  346.3 |    101.6 |    1039 |
| without Fern, Jan 2026      |      3 |               0.33 |  309.5 |     -8.9 |     928 |
| without the single best day |      3 |               0.33 |   22.5 |     -8.9 |      68 |

## H2: buy day-ahead on the first day of an event, cost $3 per MWh

|                             |   days |   share profitable |   mean |   median |   total |
|:----------------------------|-------:|-------------------:|-------:|---------:|--------:|
| All four events             |      4 |               0.5  |  255.5 |     44.3 |    1022 |
| only Elliott, Dec 2022      |      1 |               1    |  960.4 |    960.4 |     960 |
| only Jan 2024               |      1 |               0    |  -27.1 |    -27.1 |     -27 |
| only Jan 2025               |      1 |               0    |  -10.9 |    -10.9 |     -11 |
| only Fern, Jan 2026         |      1 |               1    |   99.6 |     99.6 |     100 |
| without Elliott, Dec 2022   |      3 |               0.33 |   20.5 |    -10.9 |      62 |
| without Jan 2024            |      3 |               0.67 |  349.7 |     99.6 |    1049 |
| without Jan 2025            |      3 |               0.67 |  344.3 |     99.6 |    1033 |
| without Fern, Jan 2026      |      3 |               0.33 |  307.5 |    -10.9 |     922 |
| without the single best day |      3 |               0.33 |   20.5 |    -10.9 |      62 |

## Reading

- **H1 is not disproved, and is weakly supported.** Selling day-ahead from the second day of an event made money in three of four events and on about 70% of days. Without Fern the average falls from about $57 to about $10 per MWh, so most of the size of the effect is one storm.
- **The tail is severe.** On December 24, 2022 real-time averaged $646 against $178 day-ahead: the rule lost $468 per MWh in one day, and Elliott as a whole lost money.
- **H2 fails.** Buying on the first day worked in two of four events; nearly all its profit is one day in 2022.
- **Ordinary days:** day-ahead was above real-time on 58% of days by an average of about $4 per MWh, close to the cost of trading.

## Limits

- Four events. Event dates before 2026 are approximate and taken from published reports, not from alert postings.
- A real rule needs the alert posted before 11:00 AM the day before. For Fern it was (posted January 21 for January 24 onward); for the earlier events this was not checked.
- One hub, flat costs. Actual charges on storm days were far higher than $3 per MWh.
- Several rules and thresholds could have been tried; only these two were, and nothing was tuned.
- This rule is not in the agent. It is evidence for the About tab, not a trading strategy.