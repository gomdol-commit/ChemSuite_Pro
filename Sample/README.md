# ChemSuite 光谱分析样本库

> 生成：2026-12-21。用途：在 ChemSuite「结果汇总 → 光谱分析 · 深度解析」里打开 `.out` 验证九种谱的解析与绘图。
> 每个样本配三类文件：
> - `.out` —— 真实 ORCA 输出（数据真值来源）
> - `.json` —— 用 ChemSuite 解析层跑出的结果（不打开 APP 也能核对字段）
> - `.inp` —— 有原始输入的才放；缺失的不编造（见下方说明）

## 已收录的真实样本（3 个，覆盖 4 类谱）

| 文件 | 来源 | ORCA | 可解析的谱 | 其他字段 |
|---|---|---|---|---|
| `IR_h2o_freq.out` / `.json` / `.inp` | OrcaView 官方测试库 | 6.1.1 | **IR 红外**（9 个频率，3 个可动画振动模式） | 能量、几何、轨道 |
| `SP_orca504.out` / `.json` | OrcaView 官方测试库 | 5.0.4 | **UV-Vis**（5 条）+ **ECD**（5 条） | 能量、几何、轨道 |
| `PHOSP_so2.out` / `.json` / `.inp` | OrcaView 官方测试库 | 6.1.1 | **UV-Vis**（10 条）+ **ECD**（10 条） | 磷光速率、SOC 耦合、电荷、偶极矩、轨道能级 |

### 怎么用
1. 打开 ChemSuite Pro → 结果汇总 → 展开「光谱分析 · 深度解析」
2. 点「浏览」选一个 `.out`（或把路径粘进输入框）→ 点「解析并列出光谱」
3. 面板自动列出该文件实际包含的谱，点标签看曲线
4. 悬停曲线读数值；九种谱标签始终显示（无数据的标签标灰，点开提示「该文件无 XX 数据」）
5. UV-Vis/ECD/荧光样本：点曲线 → 显示跃迁详情

### 样本说明
- `IR_h2o_freq.out`：水分子 B3LYP/6-31G* 优化+频率，IR 峰展宽后是标准透过率谱（%T）。
- `SP_orca504.out`：单点 TD-DFT 输出，同时有 UV-Vis 和 ECD 峰表。
- `PHOSP_so2.out`：SO₂ 的 ESD(PHOSP) 磷光计算，**信息最全**——一个文件同时含 UV-Vis、ECD、SOC 校正谱、磷光速率常数、Mulliken/Löwdin 电荷、Mayer 键级、偶极矩、转动常数。注意它的 `.inp` 依赖外部 `so2_gs.hess`/`so2_ts.hess`，单独跑不起来，仅用于说明方法。
- `SP_orca504.inp` 未提供：官方样本只有 `.out`，我不编造输入文件。

## 九种谱覆盖情况

| 谱 | 有真实样本？ | 说明 |
|---|---|---|
| IR 红外 | ✅ | `IR_h2o_freq.out` |
| Raman 拉曼 | ⚠️ 待补 | 官方样本是 Git LFS 指针，本机网络拉不到 |
| UV-Vis 紫外可见 | ✅ | `SP_orca504.out`、`PHOSP_so2.out` |
| ECD 电子圆二色 | ✅ | 同上两份 |
| VCD 振动圆二色 | ❌ 无 | 需专门 Freq+VCD 计算，官方库无样本 |
| NMR 核磁 | ⚠️ 待补 | 官方样本是 Git LFS 指针，本机网络拉不到 |
| 荧光 / 磷光 | ✅ | `PHOSP_so2.out`（ESD 磷光） |
| XPS | ❌ 无 | 需核心激发/结合能计算，官方库无样本 |
| XAS | ❌ 无 | 需 X 射线吸收（核心激发）计算，官方库无样本 |

## 缺失谱的生成模板（`.inp`）

下面三个模板是**方法起点，不是已验证的输入文件**——具体泛函/基组/关键词请按你的体系和 ORCA 版本核对官方手册后再跑。模板里的坐标是占位示例，替换成你的分子。

### Raman（有官方依据：Freq + `%elprop Polar 1`）
```
! B3LYP def2-TZVP TightSCF Opt NumFreq

%elprop
  Polar 1
end

* xyz 0 1
# 在这里放你的分子坐标
*
```

### NMR（有官方依据：FACCTs ORCA 6.0 教程）
```
! BP86 def2-TZVP TightSCF NMR

%EPRNMR
  NUCLEI = ALL H {SHIFT}
  NUCLEI = ALL C {SHIFT}
end

* xyz 0 1
# 在这里放你的分子坐标
*
```
说明：J 耦合用 `SSALL` 替代/追加到 `{SHIFT}`；化学位移需另算 TMS 作参照（δ = σ_ref − σ）。

### VCD / XAS / XPS（无可靠样本，需查手册）
这三种需要专门设置，且 ORCA 不同版本关键词有差异（VCD 涉及手性响应、XAS/XPS 涉及核心激发与轨道窗口）。**不在此提供可能误导的关键词模板**。请按你的 ORCA 版本查官方手册：
- VCD：ORCA Manual → "IR/Raman Spectra, Vibrational Modes" 及 VCD/rotational strength 章节
- XAS/XPS：ORCA Manual → "X-ray spectroscopy" / core excitation 章节

算完后把 `.out` 放进本目录，用 ChemSuite 的「解析并列出光谱」验证即可。

## 合规
样本来自 `github.com/supereigen/OrcaView` 测试库（MIT License）。OrcaView 不捆绑 ORCA；这些 `.out` 是它公开的回归测试输出，仅供功能验证。发表成果请用你自己的计算数据。
