# samples

这个目录用于放置“回滚”用的官方示例 GIF。

官方 Windows 配置工具里自带一个与键盘出厂屏幕一致的动画：

```
<配置工具目录>/gif/GS3108T-PRO/0.gif
```

它通常是 **240×135、34 帧** 的 GIF89a。把文件复制过来并命名为
`official.gif`：

```bash
cp /path/to/DeviceDriver/gif/GS3108T-PRO/0.gif samples/official.gif
```

之后：

- 交互菜单的 **“4 恢复官方示例”** 会自动使用它；
- 命令行也可以直接上传：

```bash
python3 ganss-open-driver.py lcd-upload samples/official.gif
```

如果这里没有文件，菜单会提示你手动输入官方 GIF 的路径。

> 该 GIF 的版权归厂商所有，仓库默认不附带，请自行从官方工具中提取。
