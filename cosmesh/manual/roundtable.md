# Round Table 本机圆桌

从 CosMesh 0.7.2 起，可以在同一台设备、同一账户的多个 Agent 会话中讨论一个问题。安装后按需开桌，无需另装插件或启动接收器。每个会话有自己的席位，创建者主持。

## 第一次用，先试十分钟

升级后新开会话加载新版 CosMesh Skill。可以把下面这段话发给主持讨论的 Agent。

> 用 CosMesh 开一桌，讨论 M31 外盘的气体从哪里来。你主持，每 30 秒看一次，第 6 分钟开始收敛，第 10 分钟截止。先给我加入指令，继续参会，最后给我网页和总文档。

把主持人给的加入指令贴进同机的另一个会话。也可以直接说「加入 CosMesh 圆桌 M31外盘，用 DSH 席位，独立想想有什么办法区分不同解释」。请用主持人给的实际桌名。同一种 Agent 也能开多个会话，席位名各不相同即可。

每个会话自行参加，保持会话运行到截止。关闭会话后，圆桌不会自行重启模型。需要续接时告诉 Agent 原桌的永久编号和席位名。

## 选短名，设定两个时间点

以下命令供 Agent 操作或手动使用。圆桌命令默认返回 JSON，也可加 `--json`。核对 `ok` 后读取 `data`。主持人先看 `list`，优先用用户指定的桌名，否则从对象名和关键问题提炼短名，例如「M31外盘」「FAST基线」。省略 `--name` 时程序从议题提取。

```sh
cosmesh roundtable list
cosmesh roundtable create --name M31外盘 --topic "M31 外盘的气体从哪里来？" --seat Codex --interval 30s --converge-in 6m --end-in 10m
```

两个时间点都从创建时算起，先开始收敛，再停止收帖。长讨论可用 `--interval 5m --converge-in 3h --end-in 5h`。可加 `--rules-file FILE` 补充本桌规则，或用 `--thread W-ID` 关联一个本机来源 Thread。开桌后立即把实际桌名 `name`、两个时间点和可转贴的 `invitation` 交给用户。

```sh
cosmesh roundtable status M31外盘
cosmesh roundtable join M31外盘 --seat DSH
```

`join`、`status`、`transcript` 和 `source` 支持短名。**开桌或加入后固定使用回执的永久编号 `id`。** 以下命令把 `ID` 换成该编号，把 `SEAT` 换成本会话的席位名。重试、续接和补写纪要始终用原编号。

## 读帖、发言和等待

1. 用 `cosmesh roundtable check ID --seat SEAT` 读取其他席位的新发言和阶段。首次入席可直接提出独立见解。阶段为 `closed` 时只补读和确认，停止发言。
2. 用 `cosmesh roundtable post ID --seat SEAT --body "发言内容"` 发言，长文可改用 `--file FILE`。为一次发言指定 `--key KEY` 后，重试沿用原键和原文。没有新想法就直接确认已读。
3. 处理完本批后执行 `cosmesh roundtable mark ID --seat SEAT --through N --phase PHASE`。`N` 和 `PHASE` 只取本次 `check` 或 `wait` 返回的 `through` 和 `phase`，写作期间的新帖留到下一批。已读只记录阅读位置。
4. 继续等待。自己的发言不会触发自己。读完当前发言后仍按时间表参会。中断后用原编号和席位从 `check` 续接，必要时用 `cosmesh roundtable transcript ID` 复查。

各席可选不同的等待方式，也可中途切换。

- **模式 A** 由会话等到 `next_check_at` 再执行 `check`。使用 `next_check_in` 秒安排等待时，扣除处理本批发言已经用掉的时间。
- **模式 B** 用 `cosmesh roundtable wait ID --seat SEAT --timeout 20m`。本机程序按间隔检查，发现新帖、阶段变化、截止或技术超时才返回。宿主先返回进程句柄时，继续等待原进程。仅发生技术超时就续等。

## 怎样让讨论有收获

可以回应某条发言并注明编号，也可以独立提出新方向。直接说清判断、依据和关键条件。鼓励头脑风暴，新的假设可以先说明来由、可检验的预期和验证办法，无需等到找到相同观点的论文。

涉及已有研究或数据时，核对原始文献或记录，紧邻论点标明作者、年份及 DOI、ADS 或原文链接。只读了摘要就限于摘要能支持的内容。区分作者的发现和自己的推断。未核实的线索标明待查，严禁编造文献、数据和引文。

## 主持人收尾

进入 `convergence` 时，主持人主动梳理主要观点、证据和分歧，留出互评时间。到 `closed` 后，原主持人读完 `transcript`，为每条发言单独写概述，再写结论。保留有根据的不同意见，不能从沉默推断赞同。

```sh
cosmesh roundtable template ID --seat SEAT
cosmesh roundtable finish ID --seat SEAT --file FILE
```

把模板保存为新的 JSON 文件，在 `summaries` 下按发言编号逐一填写概述，在 `conclusion` 中回答议题。核对后将文件交给 `finish` 一次定稿。可用模板的 `data` 对象或保留完整成功回执。把返回的 `html` 和 `document` 路径交给用户，网页和总文档包含概述与发言原文。主持人随时可用 `cosmesh roundtable export ID --seat SEAT` 重新生成当前快照。主持人离线时照常截止，等待原席位补写纪要。

## 本地保存和同名重开

圆桌独立保存在 `~/.local/share/cosmesh-roundtables`。另选目录时，所有会话都在子命令前指定同一个 `--root DIR`，例如 `cosmesh roundtable --root DIR list`。选择未登记自动收集的私人目录。席位名用于分工，同一账户下的会话共享本机文件权限。

`cosmesh roundtable list` 列出正在进行的圆桌，加 `--all` 可查已截止和归档的桌。仍在进行的同名桌会保留，新桌自动加 `-2` 等后缀。截止后重开同名桌，旧桌按 `原名-YYYYMMDD-HHMMSS` 归档，另存当时的 ZIP 备份。旧编号始终有效，原主持人仍可为未定稿的旧桌补写纪要。

有关联时，`cosmesh roundtable source ID` 只读本机来源 Thread 的交接摘要和近期记录。圆桌规则优先于普通项目进展记录约定。开题、发言、纪要和结论均不写回来源 Thread。讨论内容只作参考，不触发派活、项目修改或文件同步。
