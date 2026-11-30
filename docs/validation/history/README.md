# Historical validation evidence

历史研究结论、复现配置及仍被代码或测试使用的证据留在仓库。下表的原始载荷保存于现有本地归档，不是远端归档。

- 基线：`89f2f67756cf02f0f5ed36242ced820d4ff9eac3`（2026-11-30 更新的 `origin/main`）。
- 本地归档：`T:/FactorLab-archives/P12-01-20261130/history.zip`；同一设施也可从 `D:/Code/FactorLab-archives` 访问。
- [逐文件索引](INDEX.csv)：原始仓库路径、迁移前工作树字节数和 SHA-256；ZIP 内路径与索引一致。Windows 文本换行会使工作树大小不同于 Git blob 大小；归档恢复保留迁移前工作树字节，Git 原始字节仍可从基线提交取得。归档目录另存一份索引。
- 已对全部 930 个成员执行一次完整解压恢复及字节摘要核对，通过后才从工作树迁出。
- Git 历史未改写；基线提交也是历史原始文件的恢复来源。

## Restore

恢复到新的空目录，避免覆盖当前工作树中的有效文件：

```sh
python tools/evidence/history_archive.py restore \
  --bundle T:/FactorLab-archives/P12-01-20261130/history.zip \
  --index docs/validation/history/INDEX.csv \
  --destination local-restored-history
```

可追加一个或多个 `--path docs/validation/<study>/<file>` 只恢复所需成员；恢复后将历史工具的显式输入指向该目录。
本地归档不可访问时，在独立空目录从基线导出，例如：

```sh
git archive 89f2f67756cf02f0f5ed36242ced820d4ff9eac3 docs/validation/mc-05-f06 | tar -x -C <empty-directory>
```

## New outputs

新增研究载荷写入已忽略的 `results/<study>/`，私有数据继续使用现有私有输出目录。不要将完整运行目录复制到 `docs/validation`。该目录默认忽略新生成文件，仅自动接纳 Markdown、YAML 和本索引；必要的新测试样本或复现 JSON 应小型化并显式加入 Git。

重复文件在归档中保留各自原路径，避免改变历史收据的字节和文件集合。没有将相同摘要的不同用途文件直接视为可删除副本。

## Inventory

基线跟踪 4,794 个文件、345,393,348 Git 原始字节（329.39 MiB）。迁出 930 个文件、156,546,982 Git 原始字节（149.29 MiB）；对应迁移前工作树载荷为 160,339,488 字节，ZIP 为 16,600,726 字节（15.83 MiB）。新增归档索引、说明、恢复工具及其测试后，保留 3,868 个跟踪文件、约 180.26 MiB。

迁出集合含 15 组相同字节载荷，共 28 份重复副本、727,322 工作树字节；已一并移出主仓库，归档仍保留原路径。独立无归档删除：0 个文件、0 字节。

对可执行源码、测试、CI、部署及配置中出现的研究目录采取整体保留；另保留 YAML、名称含 config/definition/manifest/protocol/preregistration/lock/input 的复现元数据及全部 Markdown。尚未达到 40 MiB 目标：DQ/多源数据审计的中间表仍由工具读取，MC 冻结证据和 CI 基线具有保留约束，P11 当前研究证据也保留。其余目录级保守保留项如需继续缩减，应先逐文件拆分历史数据读取与最小测试夹具，不在本次迁移中改变算法或测试含义。

## alp-e01

2 个归档成员，5,835 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/alp-e01/` 筛选。

## alp-e02

4 个归档成员，96,356 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/alp-e02/` 筛选。

## azure-deploy3

2 个归档成员，15,763 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/azure-deploy3/` 筛选。

## ci-perf-03

15 个归档成员，7,585,662 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/ci-perf-03/` 筛选。

## ci-perf-07

1 个归档成员，49,968 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/ci-perf-07/` 筛选。

## ci-perf-08

6 个归档成员，2,161,246 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/ci-perf-08/` 筛选。

## ci-perf-09

1 个归档成员，3,006 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/ci-perf-09/` 筛选。

## ci-risk-selection

2 个归档成员，5,626 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/ci-risk-selection/` 筛选。

## mc-01

4 个归档成员，763,288 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-01/` 筛选。

## mc-02

2 个归档成员，742,627 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-02/` 筛选。

## mc-04

9 个归档成员，28,661 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-04/` 筛选。

## mc-05-f04a

3 个归档成员，351,957 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-05-f04a/` 筛选。

## mc-05-f06

373 个归档成员，131,753,434 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-05-f06/` 筛选。

## mc-colab-01

7 个归档成员，107,075 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-colab-01/` 筛选。

## mc-colab-03

2 个归档成员，14,455 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-colab-03/` 筛选。

## mc-grid-gpu-01

62 个归档成员，630,834 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-grid-gpu-01/` 筛选。

## mc-grid-gpu-02

2 个归档成员，139,636 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-grid-gpu-02/` 筛选。

## p10-01

6 个归档成员，107,624 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-01/` 筛选。

## p10-02

8 个归档成员，50,295 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-02/` 筛选。

## p10-05

1 个归档成员，51,476 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-05/` 筛选。

## p10-14

2 个归档成员，54,422 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-14/` 筛选。

## p10-e01

5 个归档成员，21,491 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-e01/` 筛选。

## p10-g02

1 个归档成员，1,329 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-g02/` 筛选。

## p10-g04

6 个归档成员，14,245 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-g04/` 筛选。

## p2-06

3 个归档成员，15,523 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p2-06/` 筛选。

## p2-07

8 个归档成员，299,669 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p2-07/` 筛选。

## p2-08

16 个归档成员，1,189,298 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p2-08/` 筛选。

## p2-09

19 个归档成员，62,528 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p2-09/` 筛选。

## p2-data-02

26 个归档成员，41,652 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p2-data-02/` 筛选。

## p3-01

6 个归档成员，12,230 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-01/` 筛选。

## p3-02

2 个归档成员，891 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-02/` 筛选。

## p3-03

18 个归档成员，203,446 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-03/` 筛选。

## p3-04

4 个归档成员，3,263 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-04/` 筛选。

## p3-05

2 个归档成员，1,938 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-05/` 筛选。

## p3-06

2 个归档成员，860 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-06/` 筛选。

## p3-07a

2 个归档成员，1,566 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-07a/` 筛选。

## p3-07b

54 个归档成员，2,406,065 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-07b/` 筛选。

## p3-08

6 个归档成员，96,397 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-08/` 筛选。

## p3-10

4 个归档成员，9,390 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-10/` 筛选。

## p3-r14

18 个归档成员，1,070,322 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-r14/` 筛选。

## p3-r15

13 个归档成员，125,707 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-r15/` 筛选。

## p4-03

4 个归档成员，125,454 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p4-03/` 筛选。

## p5-d01

2 个归档成员，204,448 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p5-d01/` 筛选。

## p5-r01

3 个归档成员，56,993 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p5-r01/` 筛选。

## p6-b02

3 个归档成员，37,414 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p6-b02/` 筛选。

## p7-03

11 个归档成员，970,263 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-03/` 筛选。

## p7-d01

1 个归档成员，83,702 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-d01/` 筛选。

## p7-d03a

2 个归档成员，5,802 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-d03a/` 筛选。

## p7-m01

2 个归档成员，165,848 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m01/` 筛选。

## p7-m02a

2 个归档成员，39,501 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m02a/` 筛选。

## p7-m03

3 个归档成员，17,809 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m03/` 筛选。

## p7-m05

1 个归档成员，4,869 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m05/` 筛选。

## p7-m06

4 个归档成员，13,222 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m06/` 筛选。

## p7-m09d03

1 个归档成员，22,860 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m09d03/` 筛选。

## p7-m10a

2 个归档成员，13,827 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m10a/` 筛选。

## p7-m11

1 个归档成员，13,279 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m11/` 筛选。

## p7-m12a

1 个归档成员，209,249 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m12a/` 筛选。

## p7-m14

2 个归档成员，5,255 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m14/` 筛选。

## p7-m15

6 个归档成员，521,035 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m15/` 筛选。

## p7-m16

5 个归档成员，199,912 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m16/` 筛选。

## p7-m17

4 个归档成员，29,949 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m17/` 筛选。

## p7-m19

2 个归档成员，39,927 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19/` 筛选。

## p7-m19-f01

2 个归档成员，15,633 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19-f01/` 筛选。

## p7-m19-f02

1 个归档成员，2,944 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19-f02/` 筛选。

## p7-m19-f03

1 个归档成员，1,523 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19-f03/` 筛选。

## p7-m19-f04

1 个归档成员，18,079 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19-f04/` 筛选。

## p7-m19-f05

1 个归档成员，1,655 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19-f05/` 筛选。

## p7-m19-f12

4 个归档成员，68,001 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19-f12/` 筛选。

## p7-r01

2 个归档成员，872,929 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r01/` 筛选。

## p7-r04b-e04

10 个归档成员，45,305 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r04b-e04/` 筛选。

## p7-r06

7 个归档成员，95,655 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r06/` 筛选。

## p7-r06-f01

1 个归档成员，2,931 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r06-f01/` 筛选。

## p7-r08

5 个归档成员，41,000 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r08/` 筛选。

## p7-r13-f01

5 个归档成员，83,005 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r13-f01/` 筛选。

## p7-r13-f02

9 个归档成员，107,656 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r13-f02/` 筛选。

## p7-r13-f03

6 个归档成员，36,429 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r13-f03/` 筛选。

## p8-perf01

15 个归档成员，211,206 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p8-perf01/` 筛选。

## p8-s01

7 个归档成员，133,491 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p8-s01/` 筛选。

## p8-s03

10 个归档成员，84,344 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p8-s03/` 筛选。

## p9-c03

17 个归档成员，4,605,852 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p9-c03/` 筛选。

## p9-s01

4 个归档成员，76,461 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p9-s01/` 筛选。

## p9-s01b

5 个归档成员，153,242 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p9-s01b/` 筛选。

## p9-s02

13 个归档成员，482,296 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p9-s02/` 筛选。

## release-01

4 个归档成员，14,549 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/release-01/` 筛选。

## v69-f03

7 个归档成员，95,913 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/v69-f03/` 筛选。

## v69-f04

2 个归档成员，11,715 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/v69-f04/` 筛选。
