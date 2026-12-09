"""English UI catalogue. User content is never translated."""
ENGLISH = {'操作已取消；已经完成的文件保留。': 'Cancelled; completed files have been kept.',
 '设置': 'Settings',
 '源缓存目录': 'Source cache folder',
 '备份根目录': 'Backup root folder',
 '选择…': 'Browse…',
 '扫描间隔': 'Scan interval',
 '缓存持续减少时自动开始新会话': 'Start a new session when source files remain missing',
 '会话划分': 'Session detection',
 '备份': 'Backup',
 '读取 Roblox 日志并获取体验信息': 'Read Roblox logs and retrieve experience details',
 '体验识别': 'Experience detection',
 'Player 日志目录': 'Player log folder',
 '请求语言': 'API request language',
 '获取失败后自动重试': 'Retry automatically after a failed request',
 '自动重试': 'Automatic retry',
 ' 秒': ' seconds',
 '失败后等待': 'Retry delay',
 '建议 15 秒；服务器限流时会等得更久。语言是请求偏好，实际内容由 Roblox 决定。\n更改语言用于之后的请求；已有会话可用“重新获取”更新。': '15 seconds recommended; rate '
                                                                              'limits may require a longer wait. '
                                                                              'Roblox decides which translations '
                                                                              'are available.\n'
                                                                              'Language changes affect future '
                                                                              'requests. Use Refresh details to '
                                                                              'update an existing session.',
 '体验': 'Experience',
 '音频缓存上限': 'Audio cache limit',
 '实时备份先生成完整缓存，再提交正式文件。试听与波形读取缓存副本。\n历史音频按需载入；自动清理较旧的缓存，播放中和待恢复备份的文件始终保留。\n缓存位置位于程序设置目录的 audio-cache；清理缓存不会删除正式备份。': 'New '
                                                                                                                    'backups '
                                                                                                                    'are '
                                                                                                                    'staged '
                                                                                                                    'in '
                                                                                                                    'the '
                                                                                                                    'cache '
                                                                                                                    'before '
                                                                                                                    'being '
                                                                                                                    'committed. '
                                                                                                                    'Playback '
                                                                                                                    'and '
                                                                                                                    'waveforms '
                                                                                                                    'use '
                                                                                                                    'cached '
                                                                                                                    'copies.\n'
                                                                                                                    'Historical '
                                                                                                                    'audio '
                                                                                                                    'loads '
                                                                                                                    'on '
                                                                                                                    'demand. '
                                                                                                                    'Active '
                                                                                                                    'and '
                                                                                                                    'pending-recovery '
                                                                                                                    'files '
                                                                                                                    'are '
                                                                                                                    'protected '
                                                                                                                    'from '
                                                                                                                    'cleanup.\n'
                                                                                                                    'The '
                                                                                                                    'cache '
                                                                                                                    'is '
                                                                                                                    'stored '
                                                                                                                    'in '
                                                                                                                    'audio-cache '
                                                                                                                    'within '
                                                                                                                    'the '
                                                                                                                    'profile. '
                                                                                                                    'Cleaning '
                                                                                                                    'it '
                                                                                                                    'does '
                                                                                                                    'not '
                                                                                                                    'delete '
                                                                                                                    'backups.',
 '缓存': 'Cache',
 '文件会先等待写入稳定。浏览历史会话时，实时备份继续进行。\n音频使用原文件名规则；每个会话在音频旁保存 index.json。': 'Files are backed up once writing has '
                                                                    'settled. Live backup continues while '
                                                                    'browsing history.\n'
                                                                    'Audio naming is preserved; each session has '
                                                                    'an index.json alongside its audio.',
 '选择目录': 'Choose a folder',
 'Audio Archive {0} · Roblox 音频备份': 'Audio Archive {0} · Roblox Audio Backup',
 'Audio Archive {0} 已就绪。单击音频内置播放；右键或播放器按钮可使用系统播放器打开。': 'Audio Archive {0} is ready. Click audio to preview; use '
                                                       'the context menu or player button to open it in your '
                                                       'system player.',
 '留住声音，随时回听。': 'Keep your sounds. Listen again anytime.',
 '备份已开启': 'Backup on',
 '新建会话': 'New session',
 '展开体验': 'Show experience',
 '历史会话…': 'History…',
 '当前会话 · 实时备份': 'Current session · Live backup',
 '回到实时': 'Back to live',
 '刷新': 'Refresh',
 '搜索名称、标题或原文件名': 'Search filenames, titles or original names',
 '全部格式': 'All formats',
 '未知': 'Unknown',
 '源缓存': 'Source cache',
 '等待扫描': 'Waiting to scan',
 '备份音频': 'Backup audio',
 '文件写入稳定后将自动备份': 'Files are backed up once writing has settled',
 '尚无备份音频 · 等待缓存出现，或选择历史会话': 'No backup audio yet · Waiting for files, or select a historical session',
 '会话体验': 'Session experience',
 '重新获取': 'Refresh details',
 '修复图标': 'Repair icon',
 '试听播放器': 'Audio preview',
 '声': '♪',
 '未选择音频': 'No audio selected',
 '系统播放器打开': 'System player',
 '上一首': 'Previous',
 '播放': 'Play',
 '下一首': 'Next',
 '停止': 'Stop',
 '播完停止': 'Stop after track',
 '顺序播放': 'Play in order',
 '单曲循环': 'Repeat track',
 '音量': 'Volume',
 '本地处理 · 音频文件保持原样': 'Local processing · Original audio preserved',
 '取消操作': 'Cancel operation',
 '文件': 'File',
 '复制文件': 'Copy files',
 '复制路径文本': 'Copy paths as text',
 '另存为选中音频…': 'Save selected audio as…',
 '另存为全部音频…': 'Save all audio as…',
 '导出整个会话（含 JSON）…': 'Export session with JSON…',
 '导入旧版设置…': 'Import legacy settings…',
 '退出': 'Exit',
 '视图': 'View',
 '显示源缓存面板': 'Show source cache panel',
 '列表背景波形': 'List background waveforms',
 '显示日志': 'Show log',
 '清空日志': 'Clear log',
 '导出日志…': 'Export log…',
 '工具': 'Tools',
 '新建备份会话': 'Create a backup session',
 '清理未使用的试听缓存': 'Clean unused audio cache',
 '重建索引 / 导入旧版标记': 'Rebuild index / Import legacy tags',
 '检查备份完整性': 'Verify backup integrity',
 '清理 Roblox 源缓存…': 'Clean Roblox source cache…',
 '重置设置…': 'Reset settings…',
 '帮助': 'Help',
 '使用说明': 'User guide',
 '关于': 'About',
 'Audio Archive {0}\nRoblox 音频缓存备份与试听\n\n原项目：星ベ空\nPySide6 · NumPy · miniaudio\n\n所有素材在本机处理，不上传音频。': 'Audio '
                                                                                                    'Archive {0}\n'
                                                                                                    'Roblox audio '
                                                                                                    'backup and '
                                                                                                    'preview\n'
                                                                                                    '\n'
                                                                                                    'Original '
                                                                                                    'project: '
                                                                                                    '星ベ空\n'
                                                                                                    'PySide6 · '
                                                                                                    'NumPy · '
                                                                                                    'miniaudio\n'
                                                                                                    '\n'
                                                                                                    'Audio is '
                                                                                                    'processed '
                                                                                                    'locally and '
                                                                                                    'is never '
                                                                                                    'uploaded.',
 '日志': 'Log',
 '收起体验': 'Hide experience',
 '正在处理…': 'Working…',
 '正在安全结束当前操作…': 'Finishing the current operation safely…',
 '更新体验目录…': 'Updating experience folder…',
 '体验信息暂未更新：{0}': 'Experience details could not be updated: {0}',
 '扫描缓存…': 'Scanning source cache…',
 '体验目录已更新：{0}': 'Experience folder updated: {0}',
 '等待缓存目录出现': 'Waiting for the source cache folder',
 '{0} 个缓存文件': '{0} source files',
 '浏览历史 · 实时备份继续': 'Browsing history · Live backup continues',
 '备份已暂停': 'Backup paused',
 '正在监测新音频': 'Watching for new audio',
 '检测到旧文件缺失 · 确认期间暂缓写入': 'Missing files detected · Waiting for confirmation before writing',
 '备份已暂停 · 会话变化仍在监测': 'Backup paused · Session changes are being observed',
 '等待源缓存目录出现 · 可在设置中修改路径': 'Waiting for source folder · Change its location in Settings',
 '已加载 {0} 个音频 · 加载中…': '{0} audio files loaded · Loading…',
 '历史 · {0} / {1}': 'History · {0} / {1}',
 '已清理 {0} 试听缓存，剩余 {1}；播放中及待恢复文件保留，正式备份未改动。': 'Removed {0} of unused audio cache; {1} remains. Active and '
                                             'pending-recovery files were kept; backups were not changed.',
 '清理未使用的试听缓存…': 'Cleaning unused audio cache…',
 '刷新会话…': 'Refreshing session…',
 '{0} 个音频 · {1}': '{0} audio files · {1}',
 '尚未识别': 'Not identified',
 '体验识别已关闭，可在设置中开启。': 'Experience detection is disabled. Enable it in Settings.',
 '<p>尚无备份会话</p><p>{0}</p><p>开始备份后在这里显示此会话的体验信息。</p>': '<p>No backup session yet</p><p>{0}</p><p>Experience '
                                                      'details will appear here after backup starts.</p>',
 '等待体验信息': 'Waiting for experience details',
 '历史会话': 'Historical session',
 '当前备份会话': 'Current backup session',
 '<p>Place ID：{0}<br>Universe ID：{1}<br>服务器 ID：<br>{2}</p>': '<p>Place ID: {0}<br>Universe ID: {1}<br>Server '
                                                             'ID:<br>{2}</p>',
 '<p>获取失败：{0}<br>': '<p>Request failed: {0}<br>',
 '自动重试已开启（间隔 {0} 秒，限流时延长）。': 'Automatic retries are enabled (base delay: {0} seconds; longer after repeated '
                             'failures or rate limits).',
 '可手动重新获取。': 'You can refresh details manually.',
 '<p>体验信息已保存。</p>': '<p>Experience details saved.</p>',
 '<p>封面已保存，目录名称与图标将在文件空闲时更新。试听中可按“停止”释放文件。</p>': '<p>Cover saved. Folder name and icon will update when files are '
                                                 'idle. Stop playback to release the original file.</p>',
 '<p>正在等待获取体验详情与方形封面…</p>': '<p>Waiting for experience details and square cover…</p>',
 '<p>此会话尚无可靠的体验记录；不会用其他游戏的信息补写。</p>': '<p>This session has no reliable experience identity. Details from another '
                                      'game will not be used.</p>',
 '<p>目录更新待重试：{0}</p>': '<p>Folder update needs retry: {0}</p>',
 '保存体验信息…': 'Saving experience details…',
 '重新获取此会话的体验信息…': "Refreshing this session's experience details…",
 '文件夹图标已修复；资源管理器缓存可能需要刷新。': 'Folder icon repaired. File Explorer may need a refresh.',
 '修复文件夹图标…': 'Repairing folder icon…',
 '没有匹配的音频': 'No matching audio',
 '音频文件已不存在，请刷新列表。': 'The audio file no longer exists. Refresh the list.',
 '无法载入试听缓存 · 可重试播放': 'Could not prepare audio cache · Retry playback',
 '准备试听缓存…': 'Preparing audio cache…',
 '取消': 'Cancel',
 '无法生成波形 · 可使用系统播放器打开': 'Could not generate waveform · Open in your system player',
 '暂停': 'Pause',
 '另存为…': 'Save as…',
 '使用系统播放器打开': 'Open in system player',
 '打开文件所在位置': 'Show file in folder',
 '已复制 {0} 个文件，可在资源管理器粘贴': 'Copied {0} files. You can paste them in File Explorer.',
 '请先选择要另存为的音频。': 'Select audio files to save first.',
 '音频另存为': 'Save audio as',
 '所有文件 (*)': 'All files (*)',
 '目标与源文件相同，请选择其他位置。': 'The destination is the same as the source. Choose another location.',
 '选择导出目录': 'Choose an export folder',
 '已另存为 {0} 个音频文件。': 'Saved {0} audio files.',
 '正在复制音频…': 'Copying audio…',
 '当前没有可导出的会话。': 'There is no session to export.',
 '导出整个会话到…': 'Export entire session to…',
 '整个会话已导出到：{0}': 'Session exported to: {0}',
 '正在导出会话…': 'Exporting session…',
 '已新建会话：{0}': 'New session created: {0}',
 '创建新会话…': 'Creating a new session…',
 '已开启备份': 'Backup enabled',
 '已暂停新备份，列表和试听仍可使用；已开始的复制会安全完成。': 'New backups paused. Browsing and playback remain available; an in-progress '
                                  'copy will finish safely.',
 '请先选择一个会话。': 'Select a session first.',
 '索引已重建：{0} 个音频；音频文件未改写。': 'Index rebuilt: {0} audio files. Audio content was not modified.',
 '读取旧标记并重建 JSON 索引…': 'Reading legacy tags and rebuilding JSON index…',
 '通过校验：{0} 个\n需要检查：{1} 个': 'Verified: {0}\nNeeds attention: {1}',
 '完整性检查': 'Integrity check',
 '检查文件完整性…': 'Verifying file integrity…',
 '源目录和备份目录不能为空。': 'The source and backup folder paths cannot be empty.',
 '设置已保存，下次扫描使用新设置。': 'Settings saved. The next scan will use the new settings.',
 '应用设置…': 'Applying settings…',
 '选择旧版 config.json': 'Choose a legacy config.json',
 '旧设置无法导入：{0}': 'Could not import legacy settings: {0}',
 '重置设置': 'Reset settings',
 '恢复默认设置？所有备份音频及会话 JSON 都会保留。': 'Restore default settings? All backup audio and session JSON files will be kept.',
 '清理功能仅用于默认 Roblox sounds 缓存目录，自定义源目录请自行管理。': 'Cleanup is available only for the default Roblox sounds cache. '
                                              'Manage custom source folders manually.',
 '清理源缓存': 'Clean source cache',
 '请先关闭 Roblox。\n\n将 {0} 内的文件移入备份根目录的 .quarantine 文件夹，便于找回；不删除历史备份。\n\n是否继续？': 'Close Roblox first.\n'
                                                                              '\n'
                                                                              'Files in {0} will be moved to '
                                                                              '.quarantine under the backup root '
                                                                              'so they can be recovered. '
                                                                              'Historical backups will not be '
                                                                              'deleted.\n'
                                                                              '\n'
                                                                              'Continue?',
 '清理已取消': 'Cleanup cancelled',
 '已移出 {0} 个缓存文件，可从 {1} 找回。': 'Moved {0} source files. Recover them from {1} if needed.',
 '正在移出源缓存…': 'Moving source cache files…',
 '导出日志': 'Export log',
 '文本 (*.txt)': 'Text (*.txt)',
 '设置保存失败：{0}': 'Could not save settings: {0}',
 '1. 程序监测 %TEMP%/Roblox/sounds；目录不存在时会等待，可在设置中修改。\n2. 文件稳定后自动备份到 日期/时分秒/，原名与校验信息写入 index.json。\n3. 单击备份音频播放，再次单击可暂停；Ctrl/Shift 多选不会启动播放。双击不打开系统播放器。\n4. 点击或拖动波形跳转，暂停状态跳转后仍保持暂停；左右方向键快退/快进 5 秒。\n5. Ctrl+C 复制文件，可在资源管理器粘贴；系统播放器入口位于右键和底部播放器。\n6. 查看历史会话时实时备份继续。旧目录和旧标签可读取，使用工具菜单重建 JSON 索引。\n\n内置试听支持 WAV、MP3、FLAC、Ogg Vorbis；不支持的编码仍可备份及复制。\n窄窗口使用页签；源缓存面板和日志可从视图菜单切换。播放设备不可用时备份仍能正常运行。': '1. '
                                                                                                                                                                                                                                                                                                                                                                                          'Watches '
                                                                                                                                                                                                                                                                                                                                                                                          '%TEMP%/Roblox/sounds. '
                                                                                                                                                                                                                                                                                                                                                                                          'A '
                                                                                                                                                                                                                                                                                                                                                                                          'missing '
                                                                                                                                                                                                                                                                                                                                                                                          'folder '
                                                                                                                                                                                                                                                                                                                                                                                          'is '
                                                                                                                                                                                                                                                                                                                                                                                          'allowed; '
                                                                                                                                                                                                                                                                                                                                                                                          'change '
                                                                                                                                                                                                                                                                                                                                                                                          'it '
                                                                                                                                                                                                                                                                                                                                                                                          'in '
                                                                                                                                                                                                                                                                                                                                                                                          'Settings.\n'
                                                                                                                                                                                                                                                                                                                                                                                          '2. '
                                                                                                                                                                                                                                                                                                                                                                                          'Stable '
                                                                                                                                                                                                                                                                                                                                                                                          'files '
                                                                                                                                                                                                                                                                                                                                                                                          'are '
                                                                                                                                                                                                                                                                                                                                                                                          'backed '
                                                                                                                                                                                                                                                                                                                                                                                          'up '
                                                                                                                                                                                                                                                                                                                                                                                          'into '
                                                                                                                                                                                                                                                                                                                                                                                          'date/time '
                                                                                                                                                                                                                                                                                                                                                                                          'folders, '
                                                                                                                                                                                                                                                                                                                                                                                          'with '
                                                                                                                                                                                                                                                                                                                                                                                          'original '
                                                                                                                                                                                                                                                                                                                                                                                          'names '
                                                                                                                                                                                                                                                                                                                                                                                          'and '
                                                                                                                                                                                                                                                                                                                                                                                          'hashes '
                                                                                                                                                                                                                                                                                                                                                                                          'in '
                                                                                                                                                                                                                                                                                                                                                                                          'index.json.\n'
                                                                                                                                                                                                                                                                                                                                                                                          '3. '
                                                                                                                                                                                                                                                                                                                                                                                          'Click '
                                                                                                                                                                                                                                                                                                                                                                                          'audio '
                                                                                                                                                                                                                                                                                                                                                                                          'to '
                                                                                                                                                                                                                                                                                                                                                                                          'play '
                                                                                                                                                                                                                                                                                                                                                                                          'or '
                                                                                                                                                                                                                                                                                                                                                                                          'pause. '
                                                                                                                                                                                                                                                                                                                                                                                          'Ctrl/Shift '
                                                                                                                                                                                                                                                                                                                                                                                          'selection '
                                                                                                                                                                                                                                                                                                                                                                                          'does '
                                                                                                                                                                                                                                                                                                                                                                                          'not '
                                                                                                                                                                                                                                                                                                                                                                                          'start '
                                                                                                                                                                                                                                                                                                                                                                                          'playback. '
                                                                                                                                                                                                                                                                                                                                                                                          'Double-click '
                                                                                                                                                                                                                                                                                                                                                                                          'does '
                                                                                                                                                                                                                                                                                                                                                                                          'not '
                                                                                                                                                                                                                                                                                                                                                                                          'open '
                                                                                                                                                                                                                                                                                                                                                                                          'a '
                                                                                                                                                                                                                                                                                                                                                                                          'system '
                                                                                                                                                                                                                                                                                                                                                                                          'player.\n'
                                                                                                                                                                                                                                                                                                                                                                                          '4. '
                                                                                                                                                                                                                                                                                                                                                                                          'Click '
                                                                                                                                                                                                                                                                                                                                                                                          'or '
                                                                                                                                                                                                                                                                                                                                                                                          'drag '
                                                                                                                                                                                                                                                                                                                                                                                          'the '
                                                                                                                                                                                                                                                                                                                                                                                          'waveform '
                                                                                                                                                                                                                                                                                                                                                                                          'to '
                                                                                                                                                                                                                                                                                                                                                                                          'seek. '
                                                                                                                                                                                                                                                                                                                                                                                          'Seeking '
                                                                                                                                                                                                                                                                                                                                                                                          'while '
                                                                                                                                                                                                                                                                                                                                                                                          'paused '
                                                                                                                                                                                                                                                                                                                                                                                          'stays '
                                                                                                                                                                                                                                                                                                                                                                                          'paused; '
                                                                                                                                                                                                                                                                                                                                                                                          'arrow '
                                                                                                                                                                                                                                                                                                                                                                                          'keys '
                                                                                                                                                                                                                                                                                                                                                                                          'seek '
                                                                                                                                                                                                                                                                                                                                                                                          'by '
                                                                                                                                                                                                                                                                                                                                                                                          '5 '
                                                                                                                                                                                                                                                                                                                                                                                          'seconds.\n'
                                                                                                                                                                                                                                                                                                                                                                                          '5. '
                                                                                                                                                                                                                                                                                                                                                                                          'Ctrl+C '
                                                                                                                                                                                                                                                                                                                                                                                          'copies '
                                                                                                                                                                                                                                                                                                                                                                                          'actual '
                                                                                                                                                                                                                                                                                                                                                                                          'files '
                                                                                                                                                                                                                                                                                                                                                                                          'for '
                                                                                                                                                                                                                                                                                                                                                                                          'pasting '
                                                                                                                                                                                                                                                                                                                                                                                          'in '
                                                                                                                                                                                                                                                                                                                                                                                          'File '
                                                                                                                                                                                                                                                                                                                                                                                          'Explorer. '
                                                                                                                                                                                                                                                                                                                                                                                          'The '
                                                                                                                                                                                                                                                                                                                                                                                          'context '
                                                                                                                                                                                                                                                                                                                                                                                          'menu '
                                                                                                                                                                                                                                                                                                                                                                                          'and '
                                                                                                                                                                                                                                                                                                                                                                                          'player '
                                                                                                                                                                                                                                                                                                                                                                                          'offer '
                                                                                                                                                                                                                                                                                                                                                                                          'system '
                                                                                                                                                                                                                                                                                                                                                                                          'playback.\n'
                                                                                                                                                                                                                                                                                                                                                                                          '6. '
                                                                                                                                                                                                                                                                                                                                                                                          'Live '
                                                                                                                                                                                                                                                                                                                                                                                          'backup '
                                                                                                                                                                                                                                                                                                                                                                                          'continues '
                                                                                                                                                                                                                                                                                                                                                                                          'while '
                                                                                                                                                                                                                                                                                                                                                                                          'browsing '
                                                                                                                                                                                                                                                                                                                                                                                          'history. '
                                                                                                                                                                                                                                                                                                                                                                                          'Legacy '
                                                                                                                                                                                                                                                                                                                                                                                          'tags '
                                                                                                                                                                                                                                                                                                                                                                                          'remain '
                                                                                                                                                                                                                                                                                                                                                                                          'readable; '
                                                                                                                                                                                                                                                                                                                                                                                          'rebuild '
                                                                                                                                                                                                                                                                                                                                                                                          'the '
                                                                                                                                                                                                                                                                                                                                                                                          'JSON '
                                                                                                                                                                                                                                                                                                                                                                                          'index '
                                                                                                                                                                                                                                                                                                                                                                                          'from '
                                                                                                                                                                                                                                                                                                                                                                                          'Tools.\n'
                                                                                                                                                                                                                                                                                                                                                                                          '\n'
                                                                                                                                                                                                                                                                                                                                                                                          'Built-in '
                                                                                                                                                                                                                                                                                                                                                                                          'preview '
                                                                                                                                                                                                                                                                                                                                                                                          'supports '
                                                                                                                                                                                                                                                                                                                                                                                          'WAV, '
                                                                                                                                                                                                                                                                                                                                                                                          'MP3, '
                                                                                                                                                                                                                                                                                                                                                                                          'FLAC '
                                                                                                                                                                                                                                                                                                                                                                                          'and '
                                                                                                                                                                                                                                                                                                                                                                                          'Ogg '
                                                                                                                                                                                                                                                                                                                                                                                          'Vorbis. '
                                                                                                                                                                                                                                                                                                                                                                                          'Other '
                                                                                                                                                                                                                                                                                                                                                                                          'formats '
                                                                                                                                                                                                                                                                                                                                                                                          'can '
                                                                                                                                                                                                                                                                                                                                                                                          'still '
                                                                                                                                                                                                                                                                                                                                                                                          'be '
                                                                                                                                                                                                                                                                                                                                                                                          'backed '
                                                                                                                                                                                                                                                                                                                                                                                          'up '
                                                                                                                                                                                                                                                                                                                                                                                          'and '
                                                                                                                                                                                                                                                                                                                                                                                          'copied.\n'
                                                                                                                                                                                                                                                                                                                                                                                          'Narrow '
                                                                                                                                                                                                                                                                                                                                                                                          'windows '
                                                                                                                                                                                                                                                                                                                                                                                          'use '
                                                                                                                                                                                                                                                                                                                                                                                          'tabs. '
                                                                                                                                                                                                                                                                                                                                                                                          'Source '
                                                                                                                                                                                                                                                                                                                                                                                          'and '
                                                                                                                                                                                                                                                                                                                                                                                          'log '
                                                                                                                                                                                                                                                                                                                                                                                          'panels '
                                                                                                                                                                                                                                                                                                                                                                                          'are '
                                                                                                                                                                                                                                                                                                                                                                                          'controlled '
                                                                                                                                                                                                                                                                                                                                                                                          'from '
                                                                                                                                                                                                                                                                                                                                                                                          'View. '
                                                                                                                                                                                                                                                                                                                                                                                          'Audio '
                                                                                                                                                                                                                                                                                                                                                                                          'device '
                                                                                                                                                                                                                                                                                                                                                                                          'failures '
                                                                                                                                                                                                                                                                                                                                                                                          'do '
                                                                                                                                                                                                                                                                                                                                                                                          'not '
                                                                                                                                                                                                                                                                                                                                                                                          'stop '
                                                                                                                                                                                                                                                                                                                                                                                          'backup.',
 '正在安全结束后台任务…': 'Finishing background tasks safely…',
 '音频没有有效的时长或采样率': 'Audio has no valid duration or sample rate',
 '波形加载已取消': 'Waveform loading cancelled',
 '音频没有可解码的采样': 'Audio contains no decodable samples',
 '无法内置播放：{0}。可使用系统播放器打开；备份和文件复制仍可用。': 'Built-in playback failed: {0}. Open in your system player; backup and file '
                                      'copying remain available.',
 '音频缓存校验标识无效': 'Invalid audio cache hash',
 '音频缓存校验失败，请清理未使用的试听缓存后重试': 'Audio cache verification failed. Clean unused audio cache and retry.',
 '不是本程序的试听缓存文件': 'This is not an audio cache file owned by this application',
 '缓存加载已取消': 'Cache loading cancelled',
 '文件在载入缓存前发生变化，请重试': 'The file changed before caching. Retry.',
 '文件仍在变化，稍后再载入缓存': 'The file is still changing. Try caching it later.',
 '源路径已被另一个文件替换，请重试': 'The source path was replaced by another file. Retry.',
 '备份音频内容与索引校验不一致，未使用旧缓存；请先检查文件或重建索引': 'Backup content does not match its index. Stale cache was not used; check '
                                      'the file or rebuild the index.',
 '缓存恢复已取消': 'Cache recovery cancelled',
 '待恢复缓存记录格式无效': 'Invalid pending-cache record',
 '待恢复会话目录已不存在或被移动；保留缓存，请检查原备份目录': 'The original session folder was removed or moved. Cached audio was kept; check '
                                  'the backup folder.',
 '待恢复缓存的会话身份不一致': 'Pending-cache session identity does not match',
 '待恢复缓存元信息格式无效': 'Invalid pending-cache metadata',
 '待恢复缓存格式无效': 'Invalid pending-cache format',
 '已从完整缓存恢复正式备份：{0}': 'Recovered a backup from a complete cached snapshot: {0}',
 '缓存待恢复（未标记备份成功）：{0}': 'Cache recovery pending (backup not confirmed): {0}',
 '索引重建已取消': 'Index rebuild cancelled',
 '缺失：{0}': 'Missing: {0}',
 '没有校验记录：{0}': 'No verification record: {0}',
 '内容已变化：{0}': 'Content changed: {0}',
 '源缓存目录与备份目录不能相同或互相包含。': 'Source and backup folders must be separate and cannot contain each other.',
 '检测到源缓存文件缺失，正在确认；确认前暂缓写入当前会话。': 'Source files are missing. Confirming before writing more files into this '
                                 'session.',
 '源缓存文件持续缺失，下一批音频将进入新会话。': 'Source files remain missing. The next audio batch will start a new session.',
 '暂停期间源缓存文件持续缺失，已记录；恢复备份时先切换新会话。': 'Source files stayed missing while paused. A new session will start when '
                                   'backup resumes.',
 '体验识别暂不可用，音频备份继续：{0}': 'Experience detection is unavailable; audio backup continues: {0}',
 '无法读取源缓存目录：{0}': 'Could not read source cache: {0}',
 '扫描已取消': 'Scan cancelled',
 '已备份': 'Backed up',
 '等待写入稳定': 'Waiting for stable file',
 '待备份': 'Pending backup',
 '上一体验遗留缓存': 'Cache left from previous experience',
 '等待会话确认': 'Waiting for session confirmation',
 '新会话：{0} / {1}': 'New session: {0} / {1}',
 '缓存暂不可写，直接保存正式备份：{0}': 'Cache is not writable; saving directly to backup: {0}',
 '已备份：{0} → {1}': 'Backed up: {0} → {1}',
 '稍后重试': 'Retry later',
 '不修改请求语言': 'Do not override request language',
 '简体中文': 'Simplified Chinese',
 '繁體中文': 'Traditional Chinese',
 '日本語': 'Japanese',
 '服务器未返回有效的方形体验图标': 'The server did not return a valid square experience icon',
 '体验图标无法解码': 'Could not decode the experience icon',
 '无法生成文件夹图标': 'Could not create the folder icon',
 '此会话尚未保存体验图标，请先重试获取体验信息。': 'This session has no saved experience icon. Refresh its details first.',
 '未命名体验': 'Unnamed experience',
 '等待 Roblox Player 日志': 'Waiting for Roblox Player logs',
 '最近的 Player 日志较旧；等待新的体验记录': 'The latest Player log is old. Waiting for a new experience record.',
 '日志已连接': 'Log connected',
 '等待进入体验（尚无有效的服务器记录）': 'Waiting to join an experience (no valid server record yet)',
 '日志暂不可读：{0}': 'Log is temporarily unreadable: {0}',
 'Roblox 体验记录已变化；新的缓存音频将进入新会话。': 'Roblox experience identity changed. New audio will go into a new session.',
 '此会话没有可靠的 Roblox 体验记录，不能用当前游戏的信息补写历史会话。': "This session has no reliable Roblox identity. The current game's "
                                           'details cannot be used for this history.',
 '会话的原始目录名无效': 'Invalid original session folder name',
 '待获取的体验较多，稍后重试': 'Too many pending experience requests. Retry later.',
 'Roblox 请求暂时受限，等待后重试': 'Roblox requests are temporarily limited. Retry after waiting.',
 '响应过大': 'Response is too large',
 '服务器数据无法解析：{0}': 'Could not parse server response: {0}',
 'Roblox 未返回对应体验的数据，可能未公开或暂不可用': 'Roblox returned no matching experience. It may be private or temporarily '
                                 'unavailable.',
 '体验 ID 无效': 'Invalid experience ID',
 '暂时无法根据 Place ID 获取 Universe ID': 'Could not resolve Universe ID from Place ID',
 '体验名称为空': 'Experience name is empty',
 '方形封面暂不可用（{0}）': 'Square cover is temporarily unavailable ({0})',
 '封面地址不属于 Roblox 图片服务': 'Cover URL does not belong to Roblox image services',
 '历史会话加载已取消': 'History loading cancelled',
 '尚无体验信息': 'No experience details yet',
 '未识别': 'Not identified',
 '已识别': 'Identified',
 '待重试': 'Retry pending',
 '获取中': 'Fetching',
 '可重建索引': 'Index can be rebuilt',
 '无法读取': 'Unreadable',
 '历史会话 · Audio Archive': 'Session history · Audio Archive',
 '浏览历史会话': 'Browse session history',
 '按日期缩小范围，搜索体验名或 ID；查看历史时，实时备份继续运行。': 'Filter by date or search experience names and IDs. Live backup continues '
                                      'while browsing.',
 '搜索体验名、日期、Place / Universe / 服务器 ID': 'Search experience, date, Place / Universe / Server ID',
 '加载全部': 'Load all',
 '停止加载': 'Stop loading',
 '日期 / 时间': 'Date / Time',
 '音频': 'Audio',
 '状态': 'Status',
 '选择会话\n查看体验封面': 'Select a session\nto preview its cover',
 '正在读取会话…': 'Reading sessions…',
 '打开所在文件夹': 'Open folder',
 '关闭': 'Close',
 '打开会话': 'Open session',
 '正在后台读取会话，现有列表仍可浏览…': 'Reading sessions in the background; existing rows remain available…',
 '全部日期 · {0}': 'All dates · {0}',
 '{0}\n{1} 个会话': '{0}\n{1} sessions',
 '读取失败：': 'Read failed: ',
 '{0} 个匹配会话 / 共 {1} 个': '{0} matching sessions / {1} loaded',
 '全部日期': 'All dates',
 '最近 7 天': 'Last 7 days',
 ' · 加载中…': ' · Loading…',
 ' · 可点击加载全部查找更早的会话': ' · Use Load all to find older sessions',
 '选择一个会话后可打开，或双击列表。': 'Select a session to open, or double-click a row.',
 '尚未选择会话': 'No session selected',
 '暂无体验封面': 'No experience cover',
 '{0}\n\n{1} 个音频 · {2}\n\nPlace ID: {3}\nUniverse ID: {4}\n服务器 ID: {5}\n\n{6}': '{0}\n'
                                                                                '\n'
                                                                                '{1} audio files · {2}\n'
                                                                                '\n'
                                                                                'Place ID: {3}\n'
                                                                                'Universe ID: {4}\n'
                                                                                'Server ID: {5}\n'
                                                                                '\n'
                                                                                '{6}',
 '会话目录已不存在，请刷新列表': 'The session folder no longer exists. Refresh the list.',
 '部分文件已不存在，请刷新列表后再复制。': 'Some files no longer exist. Refresh the list before copying.',
 '文件已不存在': 'The file no longer exists',
 '操作已取消': 'Operation cancelled',
 '同一时间的会话过多，请稍后重试。': 'Too many sessions at the same timestamp. Try again later.',
 '不支持的索引版本或结构': 'Unsupported index version or structure',
 '索引中含无效文件记录': 'The index contains invalid file records',
 '索引中存在重复文件名': 'The index contains duplicate filenames',
 '索引中的数值无效': 'The index contains invalid numeric values',
 '主索引损坏，已读取上一次有效索引；建议执行索引重建。': 'The primary index is damaged. Loaded the last valid copy; rebuilding the index is '
                               'recommended.',
 '无法读取 {0}：{1}。可使用「重建索引」恢复，原音频不会修改。': 'Could not read {0}: {1}. Use Rebuild index to recover without modifying '
                                      'the original audio.',
 '恢复记录含无效路径，已停止恢复': 'Recovery record contains an invalid path; recovery stopped',
 '待恢复文件的校验值不匹配': 'Pending file hash does not match',
 '待恢复的音频校验失败，请保留文件并检查': 'Pending audio failed verification. Keep the file and inspect it.',
 '源文件仍在变化，稍后重试': 'The source file is still changing. Retry later.',
 '缓存内容校验不一致，未提交正式备份': 'Cached content hash does not match. Backup was not committed.',
 '导出已取消，已完成的文件保留': 'Export cancelled; completed files were kept',
 '源文件名': 'Source filename',
 '大小': 'Size',
 '修改时间': 'Modified',
 '音频文件': 'Audio file',
 '时长': 'Duration',
 '格式': 'Format',
 '采样率': 'Sample rate',
 '原始文件名': 'Original filename',
 '{0}\n原名：{1}\n{2}\n{3}': '{0}\nOriginal: {1}\n{2}\n{3}',
 '单击一个备份音频，开始试听': 'Click a backup audio file to preview',
 '音频波形与播放进度，点击或拖动跳转': 'Audio waveform and playback progress. Click or drag to seek.',
 '正在加载波形…': 'Loading waveform…',
 '跳转到 {0}': 'Seek to {0}',
 '自动（跟随系统）': 'Automatic (system)',
 '界面语言': 'Interface language',
 '更改界面语言后重启生效；中文系统使用简体中文，其他系统使用英文。': 'Restart to apply the interface language. Chinese systems use Simplified '
                                     'Chinese; other systems use English.',
 ' 小时': ' hours',
 '体验缓存有效期': 'Experience cache lifetime',
 '默认 24 小时；重启后仍可复用体验详情和封面。重新获取会绕过缓存。\n体验资料按 Universe ID 和请求语言保存，不共享服务器或会话身份.': '',
 '默认 24 小时；重启后仍可复用体验详情和封面。重新获取会绕过缓存。\n体验资料按 Universe ID 和请求语言保存，不共享服务器或会话身份。': 'Default: 24 hours. Experience '
                                                                               'details and covers survive '
                                                                               'restarts. Refresh details '
                                                                               'bypasses the cache.\n'
                                                                               'Shared data is keyed by Universe '
                                                                               'ID and request language; server '
                                                                               'and session identities stay '
                                                                               'separate.',
 '保存': 'Save',
 '来自缓存': 'From cache',
 '来自 API': 'From API',
 '读取中': 'Loading',
 '历史加载已停止': 'History loading stopped',
 '<p>封面已保存，目录名称与图标将在后台更新，缓存试听可继续。</p>': '<p>Cover saved. The folder name and icon will update in the background. '
                                        'Cached playback can continue.</p>',
 '这个配置目录已有程序正在运行，请使用已打开的窗口。': 'This profile is already in use. Please use the existing application window.',
 '无法启动': 'Could not start',
 '程序启动失败，详细信息已保存到：\n{0}\n\n{1}': 'Startup failed. Details were saved to:\n{0}\n\n{1}',
 '请等待历史会话加载完成，或仅导出已选中的音频。': 'Wait for history loading to finish, or export selected audio only.',
 '请等待历史会话加载完成后再重建索引。': 'Wait for history loading to finish before rebuilding the index.',
 '<p>更新失败，暂时显示旧缓存；有效期没有延长。</p>': '<p>Refresh failed; showing older cached data. Its lifetime was not '
                                 'extended.</p>'}
 # Additional preferences and safeguards introduced in 2.5.

ENGLISH.update({'{0} · 经历 {1} 次服务器切换': '{0} · unchanged across {1} server changes', '不限制（直接加载全部）': 'No limit (load all)', '专辑 ← 体验名称': 'Album from experience name', '仅清理疑似残留': 'Clean suspected files', '仅补充空缺': 'Fill empty fields', '会话身份不一致，已保留恢复文件。': 'Session identity differs; recovery files have been retained.', '体验名 + 编号 + 歌名': 'Experience + number + song', '修改备份后音频元数据': 'Edit metadata in new backup copies', '元数据': 'Metadata', '列表位于最下方时跟随新增音频': 'Follow new audio when already at the bottom', '历史加载范围': 'History range', '原文件已变化，未删除。': 'The original file changed and was not removed.', '只影响之后的备份。编号在各会话内递增，至少六位；超过六位自动扩展。\n体验信息未就绪时先保存文件，获取成功后补全名称。\n工具菜单可将隐藏设置应用到已有会话。': 'Applies to new backups. Numbers increase within each session, with at least six digits.\nFiles are saved immediately; names are completed when experience details arrive.\nUse Tools to apply the hidden-file preference to existing sessions.', '同一源文件在至少三次真实服务器切换后仍未变化、已观察至少十分钟且已有完整备份，才列为疑似残留。\n清理前再次核对源文件和备份；移入备份目录的 .quarantine，便于找回。\n自动处理仅用于默认 Roblox sounds 目录，暂停期间不执行。': 'A suspect file must remain unchanged across three server changes, be observed for ten minutes, and have a complete backup.\nSource and backup are verified again before moving to .quarantine for recovery.\nAutomatic cleanup only uses the default Roblox sounds folder and stops while paused.', '备份内容已被外部修改，已跳过标签与改名。': 'The backup was modified externally; tags and renaming were skipped.', '完整日期 + 体验名称 + 歌名': 'Full date + experience + song', '完整日期 + 歌名': 'Full date + song', '封面 ← 体验封面': 'Artwork from experience icon', '将当前隐藏设置应用到备份根目录下的已有会话？仅处理程序生成的 JSON、PNG、ICO。': 'Apply the current hidden-file preference to existing sessions? Only app-generated JSON, PNG and ICO files are affected.', '将隐藏设置应用到已有会话…': 'Apply hidden-file preference to existing sessions…', '已更新 {0} 个会话的辅助文件显示设置。': 'Updated auxiliary file visibility in {0} sessions.', '忽略': 'Ignore', '支持 MP3、Ogg Vorbis / Opus，仅修改新备份副本，不改 Roblox 源文件。\n命名中的歌名始终保留原歌曲名；缺少体验资料的字段等获取成功后补写。\n已有备份不会因更改设置而批量重写。': 'Supports MP3 and Ogg Vorbis / Opus. Only new backup copies are edited.\nFilenames retain the original song title. Missing experience fields are completed later.\nChanging preferences does not rewrite existing backups.', '文件会先等待写入稳定。浏览历史会话时，实时备份继续进行。\n每个会话在音频旁保存 index.json；暂停时停止自动检测与处理。': 'Files are backed up after writes settle. Live backup continues while browsing history.\nEach session stores index.json beside its audio. Pausing stops automatic monitoring and processing.', '文件处理暂未完成：{0}': 'File processing is pending: {0}', '新音频命名': 'New audio filenames', '无法确认 Roblox 是否已退出，请稍后重试。': 'Could not check whether Roblox is running. Please retry.', '日期 ← 首次备份时间': 'Date from first backup time', '更新辅助文件显示设置…': 'Updating auxiliary file visibility…', '最近 {0} 天': 'Last {0} days', '未识别体验': 'Unknown experience', '标签写入后的音频验证失败，原文件已保留。': 'Audio validation after tagging failed; the original backup was retained.', '核验并隔离疑似残留…': 'Verifying and quarantining suspected files…', '检测到 {0} 个疑似残留音频。重复使用的公共音效也可能符合条件，请按需处理。\n清理所有缓存：请先退出 Roblox，移出 sounds 内的全部文件。\n仅清理疑似残留：核验后隔离这些音频，可能不需要退出 Roblox。\n文件保存在备份目录的 .quarantine，历史备份不会删除。': '{0} suspected leftover files. Shared sound effects may also qualify; review before cleaning.\nClean all: exit Roblox first, then move all files out of sounds.\nClean suspected: verify and quarantine candidates; Roblox may remain open.\nFiles are retained in .quarantine under your backup root. History is kept.', '检测音频缓存残留': 'Detect leftover audio cache', '歌手 ← 体验名称': 'Artist from experience name', '歌曲名 ← 体验名称': 'Title from experience name', '此编码不支持标签写入，已保留音频原样。': 'Tag editing is unsupported for this codec; audio was retained unchanged.', '残留': 'Leftovers', '残留处理已跳过：{0}': 'Leftover cleanup skipped: {0}', '注释 ← 体验描述': 'Comment from experience description', '清理所有缓存': 'Clean all source cache', '疑似残留 {0} 个': '{0} suspected leftovers', '疑似残留已隔离：{0}': 'Suspected leftover quarantined: {0}', '疑似音频缓存残留': 'Suspected audio cache leftovers', '目标文件已变化，未覆盖。': 'The destination changed and was not overwritten.', '编号 + 体验名 + 歌名': 'Number + experience + song', '编号 + 歌名': 'Number + song', '编码': 'Codec', '自动滚动': 'Auto-scroll', '自动隔离疑似残留（不弹窗）': 'Automatically quarantine suspects (no prompt)', '覆盖': 'Replace', '请先退出 Roblox，再清理所有源缓存。': 'Exit Roblox before clearing all source cache.', '辅助文件': 'Auxiliary files', '辅助文件显示设置': 'Auxiliary file visibility', '隐藏会话 JSON、体验 PNG 和 ICO': 'Hide session JSON, experience PNG and ICO'})

ENGLISH.update({'正在确认会话 · 确认后自动继续': 'Confirming session · backup will resume automatically', '正在同步积压日志 · 完成后自动继续': 'Catching up on logs · backup will resume automatically', '正在确认体验切换 · 确认后自动继续': 'Confirming experience change · backup will resume automatically'})
ENGLISH.update({
    '此体验库有待提交的缓存，请先恢复备份后再操作。': 'This collection has an uncommitted cache backup. Resume backup to recover it before editing.',
    '保存最后的体验库状态…': 'Saving final collection state…',
    '程序启动后自动开启备份': 'Start backup automatically when the app launches',
    '仅影响下次启动；关闭后启动保持暂停，不自动扫描源缓存或日志。': 'Applies on the next launch. When disabled, backup starts paused without automatic source or log scans.',
    '添加注释': 'Write comment',
    '添加体验名称': 'Include experience name',
    '添加 Universe ID': 'Include Universe ID',
    '添加 Place ID': 'Include Place ID',
    '添加服务器 ID': 'Include server ID',
    '添加体验描述': 'Include experience description',
    '注释字段标签使用备份时的界面语言，名称和描述保留 API 返回的语言。\n仅补充空缺会保留已有注释；覆盖会替换整条注释。所有子项未选中时不清空注释。\n已确定的 ID 可先写入，名称与描述获取成功后补全。右键音频可查看完整注释。': 'Comment labels use the interface language at backup time; names and descriptions retain the API language.\nFill empty fields preserves existing comments; Replace replaces the whole comment. Selecting no content does not erase comments.\nKnown IDs can be written first, then completed when details arrive. Right-click audio to view the full comment.',
    '注释写入验证失败，原文件已保留。': 'Comment verification failed; the original backup was retained.',
    '查看完整注释…': 'View full comment…',
    '完整注释': 'Full comment',
    '此音频没有注释。': 'This audio has no comments.',
    '{0} 条注释 · {1} 个字符': '{0} comments · {1} characters',
    '复制完整注释': 'Copy full comment',
    '读取完整注释…': 'Reading full comment…',
})

ENGLISH.update({'保留 ICO 与 INI 文件夹图标': 'Keep ICO and INI folder icon', '保留 JSON（仅包含此次导出的音频）': 'Keep JSON (only the exported audio)', '保留 PNG 体验封面': 'Keep PNG experience artwork', '修改导出副本的元数据': 'Edit metadata in exported copies', '修改当前历史会话的备份音频，文件名保持原样。\n仅使用该会话保存的体验资料；修改前保留恢复副本，缺少的字段会跳过。': 'Edit audio in this history session without renaming files.\nUse its saved experience details. Originals are retained for recovery; unavailable fields are skipped.', '全部 {0} 个音频': 'All {0} audio files', '全部或选中范围以打开此窗口时的列表为准。\nJSON 会重新生成索引与校验值；ICO 与 INI 使用相对路径。\n没有保存过的体验封面或资料会跳过，不借用当前游戏的信息。': 'The file selection is captured when this window opens.\nJSON is rebuilt with matching checksums; folder icons use relative paths.\nMissing saved artwork or details are skipped. Other experiences are not used.', '准备历史元数据恢复副本…': 'Preparing history metadata recovery copies…', '准备详细另存为…': 'Preparing audio export…', '另存为': 'Save as', '另存为 {0} 个音频；在目标位置新建独立目录，保留原文件名。': 'Save {0} audio files in a new folder at the destination, keeping their filenames.', '另存为全部音频(详细)': 'Save all audio as (detailed)', '另存为选中的音频(详细)': 'Save selected audio as (detailed)', '另存为已取消，原备份保持原样。': 'Save cancelled; original backups are unchanged.', '另存为目录不存在，请先选择有效目录。': 'Choose an existing destination folder.', '只修改此次导出的副本，原备份保持原样。使用该会话已保存的体验资料。\n已有元数据也可以选择再次覆盖；缺少资料的字段会跳过并报告。': 'Only exported copies are edited, using this session’s saved experience details.\nExisting tags can be replaced again; unavailable fields are skipped and reported.', '在历史会话中显示补充元数据按钮': 'Show the metadata editing button in history sessions', '导出记录含无效或重复文件名。': 'Export records contain invalid or duplicate filenames.', '已修改 {0} 个音频，跳过 {1} 个。': 'Updated {0} audio files; skipped {1}.', '已另存为 {0} 个音频到：{1}': 'Saved {0} audio files to: {1}', '已处理 {0} / {1}': 'Processed {0} / {1}', '快速另存为': 'Quick save as', '快速另存为全部音频': 'Quick save all audio as', '快速另存为选中的音频': 'Quick save selected audio as', '恢复副本：{0}': 'Recovery copies: {0}', '有 {0} 项提示，详情已写入程序日志。': '{0} notices; details are in the application log.', '此会话没有可保留的 PNG 体验封面。': 'This session has no saved PNG experience artwork.', '此会话没有可保留的文件夹图标。': 'This session has no saved folder icon.', '缺少会话资料，已跳过字段：{0}': 'Session details unavailable; skipped fields: {0}', '补充元数据': 'Edit metadata', '补充历史音频元数据': 'Edit history audio metadata', '补充历史音频元数据…': 'Editing history audio metadata…', '详细另存为': 'Detailed save as', '请先加载一个历史会话。': 'Load a history session first.', '请等待当前另存为或元数据任务结束。': 'Wait for the current export or metadata task to finish.', '请选择备份会话目录之外的另存为位置。': 'Choose a destination outside the source backup session.', '选中的 {0} 个音频': 'Selected {0} audio files', '音频文件不存在或是链接：{0}': 'Audio file is missing or is a link: {0}', '音频记录已变化，已跳过。': 'An audio record changed and was skipped.'})

ENGLISH.update({'重命名所有导出的音频': 'Rename all exported audio', '命名方式': 'Filename style', '重命名所有文件': 'Rename all files', '无效的音频命名方式。': 'Invalid audio filename style.', '缺少首次备份时间，无法生成日期文件名。': 'The first backup time is missing; a dated filename cannot be generated.', '历史会话操作': 'History session actions', '开始重命名': 'Start renaming', '命名预览（实际重名会加后缀）：': 'Filename preview (collisions get a suffix):', '另存为 {0} 个音频；在目标位置新建独立目录。': 'Save {0} audio files in a new folder at the destination.', '默认保留原文件名。开启重命名后仅更改导出副本，并同步 JSON 索引。\n编号和日期沿用原备份，歌名保留原歌曲名。缺少体验名称时使用 Place ID 或“未识别体验”。': 'Keep original filenames by default. Renaming changes exported copies and updates their JSON index.\nNumbers and dates come from the original backups. Original song names are kept. Missing experience names use Place ID or “Unidentified experience”.', '重新命名此历史会话的 {0} 个音频，并更新 JSON 索引。\n不改音频内容、元数据和原始歌名；编号与首次备份时间保留。\n重名自动加后缀，取消时已完成的改名保留。': 'Rename {0} audio files in this history session and update its JSON index.\nAudio content, metadata, original song names, sequence numbers and first backup times are retained.\nCollisions get a suffix. Cancelling keeps completed renames.', '仅使用此会话保存的体验资料。缺少名称时使用 Place ID 或“未识别体验”；可先重新获取体验资料。': 'Use only this session’s saved experience details. Missing names use Place ID or “Unidentified experience”; you can refresh its details first.', '请等待当前文件处理任务结束。': 'Wait for the current file task to finish.', '准备历史音频改名…': 'Preparing history audio renaming…', '重命名历史音频…': 'Renaming history audio…', '已重命名 {0} 个音频，保持原名或跳过 {1} 个。': 'Renamed {0} audio files; kept or skipped {1}.', '改名前的名称记录：{0}': 'Original filename record: {0}', '恢复未完成的文件处理…': 'Recovering interrupted file changes…', '最后一个音频在 {0} 备份': 'Last audio backed up at {0}', '最后备份时间：未记录': 'Last backup time: not recorded'})

ENGLISH.update({'最后备份：{0}': 'Last backup: {0}'})
ENGLISH.update({
    '按备份时间分类（默认）': 'By backup time (default)', '按体验分类并去重': 'By experience, with deduplication',
    '备份目录样式': 'Backup folder layout', '按时间': 'By time', '按体验': 'By experience', '最近活动': 'Last activity',
    '切换只影响之后的备份；体验分类需要开启本地体验检测。': 'Changes affect future backups. Experience collections require local experience detection.',
    '为体验库创建回退版本': 'Create restore points for experience collections', '保留还原点数量': 'Restore points to keep',
    '建议保留 10 个。音频版本增量保存；修改前和收录新音频后建立还原点。': '10 points recommended. Unchanged audio versions are shared. Points are created before edits and after new audio is collected.',
    '读取 Roblox 日志并检测体验': 'Read Roblox logs and detect experiences', '从 API 获取体验信息': 'Fetch experience details from API',
    '从 API 获取封面': 'Fetch artwork from API', '本地检测与 API 获取独立。关闭获取保留已有资料；两个 API 开关都关闭时不联网。': 'Local detection and API fetching are independent. Disabling fetching keeps saved details. Both API switches off means no network requests.',
    '随体验资料更新自动应用文件修改': 'Automatically apply refreshed experience details to files',
    '文件夹名称': 'Folder name', '包含体验名称的音频文件名': 'Audio filenames containing the experience name',
    '程序添加的音频元数据': 'Audio metadata written by this application', '音频中已配置的体验元数据': 'Configured experience metadata in audio',
    '文件夹图标': 'Folder icon', '文件夹图标随新封面更新': 'Update folder icon when artwork changes',
    '自动修改默认关闭。资料变化后可在历史体验库菜单中选择应用；已有元数据和歌名受保护。': 'Automatic edits are off by default. Apply changes from the history collection menu. Existing user tags and original song titles are protected.',
    '网络': 'Network', 'API 网络代理': 'API network proxy', '使用系统代理（默认）': 'Use system proxy (default)',
    '不使用代理': 'No proxy', '手动代理': 'Manual proxy', '代理类型': 'Proxy type', '代理地址': 'Proxy host',
    '端口': 'Port', '用户名（可选）': 'Username (optional)', '密码（可选）': 'Password (optional)',
    '仅影响本程序的体验 API 和图片请求，不改变 Roblox 的连接。\n不使用代理表示不用应用层代理，系统 VPN 路由仍可能生效。': 'Applies only to this app’s experience API and image requests, not Roblox connections.\nNo proxy disables application proxies; system VPN routing may still apply.',
    '测试连接': 'Test connection', '正在测试连接…': 'Testing connection…', '连接成功。': 'Connection successful.',
    '连接失败：{0}': 'Connection failed: {0}', '请填写代理地址。': 'Enter the proxy host.',
    '需要开启体验检测': 'Experience detection required', '按体验分类需要开启体验栏中的“读取 Roblox 日志并检测体验”。': 'Enable “Read Roblox logs and detect experiences” on the Experience tab to use experience collections.',
    '按体验分类需要开启体验检测。': 'Experience collections require experience detection.',
    '创建体验库': 'Collection created', '收录新音频': 'New audio collected', '归并体验库之前': 'Before collection merge',
    '归并体验库之后': 'After collection merge', '应用体验资料之前': 'Before applying experience details',
    '应用体验资料之后': 'After applying experience details', '补充元数据之前': 'Before editing metadata',
    '重命名之前': 'Before renaming', '历史文件处理之后': 'After editing history files', '回退之前': 'Before rollback',
    '手动还原点': 'Manual restore point', '自动补充文件信息之前': 'Before completing file details',
    '文件已变化，无法建立还原点：{0}': 'File changed; restore point could not be created: {0}',
    '还原点对象损坏，请保留文件并检查。': 'A restore object is damaged. Keep the files and inspect the archive.',
    '还原点含无效路径': 'Restore point contains an invalid path', '还原点含无效对象': 'Restore point contains an invalid object',
    '还原点无效': 'Invalid restore point', '还原点身份不一致': 'Restore point identity mismatch',
    '还原点索引缺失': 'Restore point index missing', '还原点索引与音频不一致': 'Restore point index does not match audio',
    '备份已被外部修改，请先检查完整性；未执行回退。': 'The archive was modified externally. Check its integrity before rollback; no rollback was performed.',
    '目标名称被其他文件占用，未执行回退。': 'A target filename is occupied by another file. No rollback was performed.',
    '回退恢复文件发生冲突，请保留目录并检查。': 'Rollback recovery conflict. Keep the folder and inspect it.',
    '还原点暂未保存：{0}': 'Restore point not saved: {0}', '体验进入记录损坏，请保留目录并检查。': 'Visit history is damaged. Keep the folder and inspect it.',
    '备份已被外部修改，未归并体验库。': 'The archive was modified externally. Collections were not merged.',
    '体验库归并恢复目录已存在，请保留目录并检查。': 'A collection merge recovery folder already exists. Keep the folders and inspect them.',
    '回退后暂不收录': 'Collection paused for rolled-back audio', '应用体验资料更新': 'Apply experience detail updates',
    '应用体验资料更新…': 'Applying experience detail updates…', '已应用名称：{0}\n最新名称：{1}\n\n选择要更新的项目；修改前建立还原点。': 'Applied name: {0}\nLatest name: {1}\n\nSelect items to update. A restore point is created before changes.',
    '元数据使用各音频已配置的字段；未配置时使用当前元数据设置。\n只更新本体验库，不修改 Roblox 源缓存。': 'Metadata uses each audio file’s configured fields, or current metadata settings when none are configured.\nOnly this collection is updated; Roblox source cache is unchanged.',
    '应用更新': 'Apply updates', '体验资料已应用。': 'Experience details applied.',
    '尚未取得体验名称，请先重新获取资料。': 'The experience name is unavailable. Fetch details first.',
    '目标目录已存在，未覆盖。': 'The destination folder exists and was not overwritten.',
    '体验资料暂不可用': 'Experience details temporarily unavailable', '体验封面暂不可用': 'Experience artwork temporarily unavailable',
    '请先打开一个按体验分类的音频库。': 'Open an experience collection first.', '体验库还原点': 'Collection restore points',
    '回退包含音频内容、标签和索引。当前状态会先保存，便于撤销回退。\n被移除的声音在本次进入期间暂不重新收录；下次进入或选择“恢复收录”后可再次备份。\n不会修改 Roblox 源缓存，也不会移除未收录的用户文件。': 'Rollback restores audio, tags and the index. The current state is saved first so you can undo it.\nRemoved sounds are not collected again during this visit. Re-enter or choose “Resume collection” to back them up again.\nRoblox source cache and unindexed user files are unchanged.',
    '回退到此版本': 'Roll back to this version', '此版本有 {0} 个音频\n将恢复 {1} 个、移除 {2} 个、替换 {3} 个。': 'This version contains {0} audio files.\nRestore {1}, remove {2}, replace {3}.',
    '读取还原点…': 'Loading restore points…', '此体验库尚无还原点。': 'This collection has no restore points yet.',
    '正在回退体验库…': 'Rolling back collection…', '体验库已回退；回退前状态已保存。': 'Collection rolled back. The previous state was saved.',
    '建立还原点': 'Create restore point', '建立还原点…': 'Creating restore point…', '已建立手动还原点。': 'Manual restore point created.',
    '回退版本': 'Roll back version', '恢复收录': 'Resume collection', '恢复收录…': 'Resuming collection…',
    '已恢复收录当前源缓存中的音频。': 'Audio collection from the current source cache resumed.',
    '查看进入记录': 'View visit history', '体验进入记录': 'Experience visit history', '读取进入记录…': 'Loading visit history…',
    '{0} · {1} 个音频\nPlace ID: {2}\n服务器 ID: {3}': '{0} · {1} audio files\nPlace ID: {2}\nServer ID: {3}',
    '保存文件处理还原点…': 'Saving file edit restore point…', '检查体验资料缓存…': 'Checking experience cache…',
    '{0}\n\n{1} 个独立音频 · {2} 次进入\n{3} 个还原点\n\nUniverse ID: {4}\n最近 Place ID: {5}\n\n{6}': '{0}\n\n{1} unique audio files · {2} visits\n{3} restore points\n\nUniverse ID: {4}\nLatest Place ID: {5}\n\n{6}',
    '<p>API 获取已关闭；本地体验检测和音频备份继续。</p>': '<p>API fetching is disabled. Local detection and audio backup continue.</p>',
    '<p>体验资料有更新；可在历史菜单中选择应用到目录、文件名或元数据。</p>': '<p>Experience details have changed. Apply them to the folder, filenames or tags from the history menu.</p>',
    '<p>体验音频库 · {0} 次进入<br>服务器 ID 表示最近一次进入，完整记录在历史菜单中。</p>': '<p>Experience collection · {0} visits<br>Server ID refers to the latest visit. Full visit history is available in the history menu.</p>',
})

ENGLISH.update({'添加（保留已有注释）': 'Append (keep existing comments)', '性能': 'Performance', '列表波形加载': 'List waveform loading', '音频封面加载': 'Audio artwork loading', '按可见区域加载': 'Visible area', '完全加载当前会话': 'Load entire session', '将当前会话载入内存以快速试听': 'Preload current session into memory for playback', '试听内存上限': 'Playback memory limit', '默认按可见区域加载，内存试听关闭。完全加载仍分批进行，优先显示区域。\n内存模式在后台解码当前查看会话，已缓存的音频可快速播放和跳转；切换会话释放旧缓存。\n超过上限或不支持的音频使用磁盘缓存试听；上限不包含界面、解码临时空间和正在播放的音频。': 'Defaults: visible area and memory playback off. Full loading runs in batches, with visible rows first.\nMemory mode decodes the viewed session in the background for fast playback and seeking; switching sessions releases old items.\nLarge or unsupported files use disk streaming. The limit excludes UI, temporary decoding space and active playback.', '删除选中的音频': 'Delete selected audio', '删除选中的音频…': 'Delete selected audio…', '删除': 'Delete', '将音频加入黑名单': 'Blacklist this audio', '重新排序编号': 'Renumber remaining audio', '删除 {0} 个备份音频，并更新 JSON 索引。\n不会删除 Roblox 源缓存；删除标记可防止立即重新备份。': 'Delete {0} archived audio files and update the JSON index.\nRoblox source files remain untouched. Deletion markers prevent immediate reimport.', '普通删除仅在此会话／本次进入期间阻止收录。\n黑名单持续生效，可在此体验库的历史菜单中移除。\n编号重排按原备份顺序进行；首次备份时间和音频内容保留。': 'Regular deletion blocks this session/current visit only.\nBlacklists persist and can be managed from the collection history menu.\nRenumbering follows original backup order, preserving first backup times and audio content.', '音频黑名单': 'Audio blacklist', '按原始音频内容识别，仅在此体验库生效。\n选中条目后移除，可再次备份源缓存中的相同音频。': 'Matched by original audio content within this collection.\nRemove selected entries to allow the same source audio to be archived again.', '黑名单为空。': 'The blacklist is empty.', '移除选中项': 'Remove selected entries', '读取黑名单…': 'Loading blacklist…', '更新黑名单…': 'Updating blacklist…', '黑名单已更新。': 'Blacklist updated.', '已加入黑名单': 'Blacklisted', '已删除 · 本次不收录': 'Deleted · skip this visit', '已删除 {0} 个音频。': 'Deleted {0} audio files.', '正在删除音频…': 'Deleting audio…', '删除音频之前': 'Before audio deletion', '删除音频之后': 'After audio deletion', '删除标记或黑名单损坏，请保留文件并检查。': 'Deletion rules or blacklist are invalid; retain the files and investigate.', '音频记录已变化，已取消删除。': 'Audio records changed; deletion cancelled.', '缺少音频内容校验值，无法安全记录删除。': 'Missing content checksum; deletion cannot be safely recorded.', '删除记录含无效路径。': 'Deletion record contains an invalid path.', '备份已被外部修改，未执行删除。': 'Archive files were externally modified; deletion cancelled.', '删除事务身份不一致，已停止恢复。': 'Deletion transaction identity mismatch; recovery stopped.', '删除事务文件已变化，已停止恢复。': 'Deletion transaction files changed; recovery stopped.', '目标文件发生冲突，已停止恢复。': 'Target file conflict; recovery stopped.'})

ENGLISH.update({'保留手动命名': 'Keep manually named files', '手动重命名…': 'Rename manually…', '手动重命名': 'Rename manually', '文件名（扩展名保持不变）': 'File name (extension stays unchanged)', '请输入有效的 Windows 文件名，不能包含路径或保留名称。': 'Enter a valid Windows file name, without a path or reserved device name.', '同名文件已存在，请使用其他名称。': 'A file with this name already exists. Choose another name.', '正在重命名音频…': 'Renaming audio…', '音频已手动重命名：{0}': 'Audio renamed manually: {0}', '手动重命名之前': 'Before manual rename', '手动重命名之后': 'After manual rename', '缓存等待已取消': 'Cache wait cancelled', '缓存繁忙，请稍后重试。': 'Cache is busy. Please retry shortly.', '后台加载长时间没有进展，已请求停止；可以重新选择音频或会话。': 'Background loading has stalled. Stop requested; select the audio or session again.', '波形加载已停止 · 点击音频可重试': 'Waveform loading stopped · select the audio to retry'})

ENGLISH.update({
    "还原音频元数据": "Restore audio metadata",
    "还原元数据": "Restore metadata",
    "还原选中音频的元数据…": "Restore selected audio metadata…",
    "恢复已保存的修改前元数据，包括原有标题、专辑、歌手、日期、注释和封面。\n文件名、编号、首次备份时间和音频内容保持不变，并更新 JSON 索引。": "Restore saved metadata from before editing, including titles, albums, artists, dates, comments and artwork.\nKeep filenames, sequence numbers, first backup times and audio unchanged, and update the JSON index.",
    "没有恢复记录的音频会跳过，不会清空未知的原有信息。\n旧版使用最早可用的恢复副本，可能包含更早写入的元数据。\n还原前保留当前副本；还原后停止对此音频自动写入体验元数据，仍可手动补充。": "Skip audio with no recovery record; unknown original tags are never cleared.\nOlder files use the earliest available recovery copy, which may include previous edits.\nKeep a copy before restoring. Automatic experience tagging stops for restored audio; manual editing remains available.",
    "开始还原": "Restore",
    "元数据恢复记录无效。": "The metadata recovery record is invalid.",
    "此音频不支持元数据还原。": "Metadata restoration is unsupported for this audio.",
    "元数据还原验证失败，原文件已保留。": "Metadata restoration validation failed; the original file was retained.",
    "旧版元数据恢复副本校验失败。": "The legacy metadata recovery copy failed validation.",
    "没有保存修改前的元数据，已跳过。": "No metadata was saved before editing; skipped.",
    "还原元数据之前": "Before restoring metadata",
    "准备元数据还原…": "Preparing metadata restoration…",
    "正在还原音频元数据…": "Restoring audio metadata…",
    "已还原 {0} 个音频的元数据，跳过 {1} 个。": "Restored metadata for {0} audio files; skipped {1}."
})

ENGLISH.update({
    "创建时间": "Created",
    "已重复": "Duplicate",
    "添加分组": "Add group",
    "未分类": "Ungrouped",
    "编辑分组": "Edit group",
    "为分组起名": "Name the group",
    "输入分组名称": "Enter a group name",
    "选择分组颜色": "Choose group color",
    "颜色": "Color",
    "已有同名分组。": "A group with that name already exists.",
    "正在保存分组…": "Saving audio groups…",
    "分组已保存。": "Audio groups saved.",
    "分组已不存在。": "The group no longer exists.",
    "解散分组": "Disband group",
    "解散「{0}」并将其中音频移回未分类？": "Disband “{0}” and move its audio to Ungrouped?",
    "移到分组": "Move to group",
    "新建分组…": "New group…",
    "展开分组": "Expand group",
    "收起分组": "Collapse group",
    "快速另存为分组音频…": "Quick save group audio…",
    "详细另存为分组音频…": "Detailed save group audio…",
    "还原分组音频的元数据…": "Restore group audio metadata…",
    "删除分组音频…": "Delete group audio…",
    "在系统媒体传输控件注册 (SMTC)": "Register with System Media Transport Controls (SMTC)",
    "媒体按键": "Media keys",
    "{0} · {1} 个音频": "{0} · {1} audio files"
})

ENGLISH.update({
    "分组{0}": "Group {0}",
    "分组编号": "Group number",
    "自动编号": "Automatic number",
    "1–9 号用对应数字键，10 号用 0。编号越小越靠前。": "Press 1–9 for groups 1–9 and 0 for group 10. Lower numbers sort first.",
    "该分组编号已被使用。": "This group number is already in use.",
    "全部循环": "Repeat all",
    "组内循环": "Repeat group",
    "组内顺序": "Play group in order"
})

ENGLISH.update({
    "自动更新体验信息": "Automatically update experience information",
    "自动更新封面": "Automatically update cover art",
    "复制分组内文件": "Copy files in group",
    "关闭自动更新后保留已保存的资料，可用“重新获取”手动更新。体验 ID 继续随进入记录更新。": "When automatic updates are off, saved details are kept. Fetch again updates the enabled API fields on demand. IDs still follow new visits.",
    "<p>自动更新已关闭，可手动重新获取体验资料。</p>": "<p>Automatic updates are off. Fetch again to update experience details.</p>"
})

ENGLISH.update({
    '备份目录模式': 'Backup directory mode',
    '共享音频库（跨体验去重）': 'Shared Audio Library (cross-experience deduplication)',
    '所有音频显示方式': 'All Audio display',
    '文件哈希 · 原封面': 'File hash · embedded artwork',
    '首次备份体验 · 名称与封面': 'First backup experience · name and artwork',
    '最近发现体验 · 名称与封面': 'Most recent experience · name and artwork',
    '共享库按内容去重。原件保留原标签，导出与复制时可为副本设置名称和元数据。': 'The shared library deduplicates by content. Originals keep their tags. Copying and exporting can customize the name and tags of each copy.',
    '共享音频库 · 实时备份': 'Shared Audio Library · Live backup',
    '共享库历史 · {0}': 'Shared library history · {0}',
    '所有音频': 'All Audio',
    '按体验': 'By experience',
    '按时间': 'By time',
    '共享音频库历史': 'Shared Audio Library History',
    '搜索体验或进入时间': 'Search experiences or visit times',
    '显示全部进入记录': 'Show all visits',
    '读取共享音频库…': 'Reading the shared audio library…',
    '从体验分类库导入到共享库…': 'Import experience archives to the shared library…',
    '导入到共享音频库': 'Import to Shared Audio Library',
    '选择包含 Experiences 的备份根目录': 'Choose a backup root containing Experiences',
    '选中的目录没有 Experiences 文件夹。': 'The selected directory has no Experiences folder.',
    '导入可验证的原始音频和体验歌单。导入失败会跳过，原体验库全部保留。继续吗？': 'Import verifiable originals and experience playlists? Files that cannot be verified will be skipped. Existing archives will be kept.',
    '正在导入体验库…': 'Importing experience archives…',
    '无法验证原始音频：{0}': 'Could not verify the original audio: {0}',
    '有 {0} 个体验封面未能迁移。': 'Could not import {0} experience covers.',
    '新增实体 {0}；合并记录 {1}；无法验证原件 {2}；黑名单跳过 {3}。': 'New audio files: {0}. Merged records: {1}. Unverified originals: {2}. Blocklisted: {3}.',
    '添加歌单': 'Add playlist',
    '编辑歌单': 'Edit playlist',
    '加入歌单': 'Add to playlist',
    '解散歌单': 'Delete playlist',
    '解散此歌单？音频和体验关联仍会保留。': 'Delete this playlist? Its audio files and experience links will be kept.',
    '歌单编号': 'Playlist number',
    '已有同名歌单。': 'A playlist with that name already exists.',
    '该歌单编号已被使用。': 'This playlist number is already in use.',
    '数字键 1–9、0 对应歌单 1–10。': 'Press 1–9 for playlists 1–9 and 0 for playlist 10.',
    '歌单 {0}': 'Playlist {0}',
    '输入歌单名称': 'Enter a playlist name',
    '全局歌单 · {0}': 'Global playlist · {0}',
    '选择歌单。右键编辑、复制、导出或解散。': 'Select a playlist. Right-click to edit, copy files, export files or delete it.',
    '歌单循环': 'Repeat playlist',
    '歌单顺序': 'Play playlist in order',
    '从当前歌单移除': 'Remove from current playlist',
    '复制歌单内文件': 'Copy playlist files',
    '导出歌单内文件': 'Export playlist files',
    '正在保存歌单…': 'Saving playlist…',
    '编辑显示名称': 'Edit display name',
    '正在保存显示名称…': 'Saving display name…',
    '从此体验移除': 'Remove from this experience',
    '从共享库删除': 'Delete from shared library',
    '从当前体验移除 {0} 个音频，其他体验仍可使用。': 'Remove {0} audio files from this experience? They will remain available to other experiences.',
    '将 {0} 个音频移入共享库隔离区，并从所有关联体验及歌单移除。': 'Move {0} audio files to Quarantine and remove them from every linked experience and playlist?',
    '同时加入体验黑名单': 'Add to the experience blocklist',
    '同时加入全局黑名单': 'Add to the global blocklist',
    '黑名单或本次进入暂缓收录': 'Blocklisted or excluded for this visit',
    '体验黑名单': 'Experience blocklist',
    '全局黑名单': 'Global blocklist',
    '全局黑名单对共享库内的所有体验生效。': 'The global blocklist applies to every experience in the shared library.',
    '按原始音频内容识别，仅在此体验库生效。': 'Matches original audio content and applies to this experience.',
    '选中条目后移除，可再次备份源缓存中的相同音频。': 'Remove selected entries to allow the matching source audio to be backed up again.',
    '正在更新共享库音频…': 'Updating shared audio…',
    '音频出现记录': 'Audio appearances',
    '发现时间未记录': 'Discovery time unavailable',
    '复制共享库音频': 'Copy shared audio files',
    '导出共享库音频': 'Export shared audio files',
    '{0} 个音频 · 名称与标签选项仅应用于副本。': '{0} audio files · Naming and tagging apply to copies.',
    '使用显示名称': 'Use display names',
    '使用源文件名': 'Use original source names',
    '使用文件哈希': 'Use file hashes',
    '体验资料来源': 'Experience for metadata',
    '各音频首次备份体验': 'First backup experience per file',
    '各音频最近发现体验': 'Most recent experience per file',
    '不使用体验资料': 'No experience data',
    '使用当前体验的资料与封面。': 'Use this experience’s details and cover.',
    '修改导出副本的元数据': 'Edit tags on copies',
    '正在生成共享音频副本…': 'Preparing shared audio copies…',
    '共享库索引记录体验关联。请使用完整性检查验证原件。': 'The shared index records experience links. Use the integrity check to verify original files.',
    '共享库索引格式不受支持。': 'Unsupported shared library index format.',
    '共享库目录或索引不能是链接。': 'The shared library directories and index must not be links.',
    '共享库正在被另一个进程修改。': 'Another process is updating the shared library.',
    '共享库文件校验失败：{0}': 'Shared library file failed verification: {0}',
    '请选择共享库以外的目标目录。': 'Choose a destination outside the shared library.',
    '<p>所有音频</p><p>右键音频可查看它出现过的体验。也可从历史会话打开单个体验。</p>': '<p>All Audio</p><p>Right-click a file to see the experiences where it appeared. Open History to browse an individual experience.</p>',
})


ENGLISH.update({
    '重复(体验)': 'Duplicate (experience)',
    '重复(全局)': 'Duplicate (global)',
    '黑名单(体验)': 'Blocklisted (experience)',
    '黑名单(全局)': 'Blocklisted (global)',
    '正在查找原始音频…': 'Looking for original audio…',
    '迁移已取消。已提交的体验会保留，可以重新运行导入。': 'Import cancelled. Committed experiences were kept. You can run the import again.',
    '从按时间归档找回 {0} 条；还原标签并通过源哈希校验 {1} 条。': 'Recovered {0} records from time-based archives and restored {1} records with a matching original hash.',
    '备份日期': 'Backup date',
    '共享库': 'Shared library',
    '{0} 次进入': '{0} visits',
    '{0}\n\n{1} 个音频 · {2}': '{0}\n\n{1} audio files · {2}',
    'Universe ID: {0}\nPlace ID: {1}\n服务器 ID: {2}': 'Universe ID: {0}\nPlace ID: {1}\nServer ID: {2}',
    '音频信息': 'Audio information',
    '查看音频信息…': 'View audio information…',
    '正在读取音频信息…': 'Reading audio information…',
    '容器格式': 'Container format',
    '声道数': 'Channels',
    '采样位深': 'Bit depth',
    '比特率': 'Bitrate',
    '实际文件 SHA-256': 'Actual file SHA-256',
    '源音频 SHA-256': 'Source audio SHA-256',
    '索引文件 SHA-256': 'Indexed file SHA-256',
    '文件详情': 'File details',
    '标签': 'Tag',
    '值': 'Value',
    '封面数据 · {0}': 'Artwork data · {0}',
    '选择标签查看完整内容。': 'Select a tag to see its full contents.',
    '没有可读取的元数据标签。': 'No readable metadata tags.',
    '出现过的体验': 'Experiences',
    '暂无已记录的体验。': 'No recorded experiences.',
    '发现时间 {0}': 'Discovered {0}',
    '进入时间 {0}': 'Joined {0}',
    '服务器 ID': 'Server ID',
    '未记录': 'Unknown',
})

ENGLISH['二进制数据 · {0}'] = 'Binary data · {0}'

ENGLISH['正在补齐跨体验关联…'] = 'Filling in cross-experience links…'

ENGLISH.update({
    '搜索名称、原文件名或 SHA-256': 'Search by name, original filename or SHA-256',
    '缺少源哈希': 'Source hash unavailable',
    '缺少可验证的原始标签': 'Original tags could not be verified',
    '原始标签还原后哈希不匹配': 'Tag recovery did not reproduce the original hash',
    '归档缺失或校验失败': 'Archive file missing or fingerprint verification failed',
    '未迁移 {0} 条 · {1}': '{0} records skipped · {1}',
})

ENGLISH.update({
    '歌单颜色优先级': 'Playlist color priority',
    '编号越小越优先': 'Lower number first',
    '编号越大越优先': 'Higher number first',
    '共享库复制与导出': 'Shared library copy and export',
    '副本文件名': 'Copy filenames',
    '所有音频的体验资料来源': 'Experience metadata in All Audio',
    '跟随所有音频显示方式': 'Follow the All Audio display setting',
    '导出目录': 'Export folder',
    '留空时选择导出目录': 'Choose a destination when left blank',
    '不再弹出此窗口': 'Do not show this dialog again',
    '可在设置中的共享库复制与导出重新修改。': 'Change this under Shared library copy and export in Settings.',
    '修改副本元数据': 'Edit tags on copies',
    '查看上次迁移失败明细…': 'View last import failures…',
    '共享库迁移失败明细': 'Shared library import failures',
    '上次迁移没有失败记录。': 'The last import had no failures.',
    '此共享库还没有迁移报告。': 'This shared library has no import report yet.',
    '迁移报告无法读取。': 'The import report could not be read.',
    '正在读取迁移报告…': 'Reading the import report…',
    '迁移报告保存失败：{0}': 'Could not save the import report: {0}',
    '查看失败明细': 'View failure details',
    '所在目录': 'Folder',
    '未迁移原因': 'Reason skipped',
    '完整路径': 'Full path',
    '旧归档 SHA-256': 'Archive SHA-256',
    '{0} 条音频未迁移': '{0} audio records were skipped',
    '复制完整明细': 'Copy full report',
    '复制选中明细': 'Copy selected records',
    '已复制 {0} 条明细': 'Copied {0} records',
})

ENGLISH['黑名单'] = 'Blacklisted'

ENGLISH.update({
    '独立库': 'Separate archives', '共享库': 'Shared library',
    '正在统计备份存储占用…': 'Measuring backup storage…',
    '无法统计备份存储占用。': 'Could not measure backup storage.',
    '备份盘存储占用': 'Backup drive usage',
    '存储占用 · 本程序备份 {0} · 其他文件 {1} · 可用 {2}':
        'Drive usage · Audio Archive {0} · Other files {1} · Free {2}',
    '删除会话': 'Delete session', '删除整个会话…': 'Delete entire session…',
    '删除体验备份': 'Delete experience backups', '删除体验备份…': 'Delete experience backups…',
    '仅删除体验封面与体验歌单': 'Remove experience cover and playlists only',
    '删除这个体验的封面、文件夹图标和体验歌单。音频、进入记录和全局歌单均保留。':
        'Remove this experience’s artwork, folder icon, and playlists. Audio, visits, and global playlists are kept.',
    '删除体验独有音频': 'Delete audio exclusive to this experience',
    '永久删除只属于这个体验的音频。其他体验也收录过的音频及其关联保留。':
        'Permanently delete tracks found only in this experience. Shared tracks and their associations are kept.',
    '删除体验所有音频': 'Delete all audio linked to this experience',
    '永久删除这个体验收录的所有音频文件。其他体验和全局歌单也会失去这些共用音频。':
        'Permanently delete every track linked here. Other experiences and global playlists lose the same shared tracks.',
    '继续': 'Continue',
    '确认对「{0}」的整个体验执行此操作？\n\n{1}\n\n此操作无法撤销。':
        'Apply this to the entire experience “{0}”?\n\n{1}\n\nThis cannot be undone.',
    '永久删除整个会话？其中的音频、索引和还原点都会删除。\n\n{0}':
        'Permanently delete the entire session, including audio, its index, and restore points?\n\n{0}',
    '确认永久删除': 'Confirm permanent deletion',
    '删除会影响正在备份的会话。请先暂停备份。': 'Deletion affects an active backup session. Pause backup first.',
    '此会话仍有待恢复的备份。请先恢复后再删除。': 'This session has pending backups. Recover them before deleting it.',
    '已处理会话：{0}': 'Processed session: {0}',
    '正在删除会话…': 'Deleting session…',
    '会话目录的位置不安全，已取消删除。': 'Deletion was canceled because the session path is unsafe.',
    '找不到已选会话，请刷新历史列表。': 'The selected session was not found. Refresh the history list.',
    '会话已变更，请刷新后重试。': 'The session changed. Refresh and try again.',
    '会话已从列表移出，部分文件仍在 {0}。删除失败：{1}': 'The session was removed from history. Some files remain at {0}. Error: {1}',
    '索引已更新，无法清理文件 {0}：{1}': 'The index was updated, but {0} could not be removed: {1}',
    '诊断和修复共享音频库': 'Diagnose and repair the shared library',
    '正在检查共享库…': 'Checking the shared library…',
    '共享库诊断报告': 'Shared library diagnostic report',
    '尝试修复': 'Try repair',
    '已恢复 {0} 个音频索引项。': 'Recovered {0} audio index entries.',
    '没有发现共享库索引与音频文件不一致。': 'The shared library index matches the audio files.',
    '将备份现有索引，收录通过哈希验证的未索引文件，并清理无效引用。音频文件会保留。':
        'Back up the current index, add hash-verified unindexed files, and clean invalid references. Audio files are kept.',
    '无法读懂共享库索引：{0}': 'Could not read the shared library index: {0}',
    '缺少索引中的音频：{0}': 'Indexed audio is missing: {0}',
    '音频校验失败：{0}': 'Audio hash verification failed: {0}',
    '无效的音频索引项 {0}：{1}': 'Invalid indexed audio {0}: {1}',
    '上次删除未清理的音频：{0}': 'Audio left behind by a previous deletion: {0}',
    '未完成的临时文件：{0}': 'Incomplete temporary file: {0}',
    '可恢复到索引的音频：{0}': 'Audio can be restored to the index: {0}',
    '未收录或哈希不匹配的文件：{0}': 'Unindexed or mismatched file: {0}',
    '索引引用不一致：{0} → {1}': 'Inconsistent index reference: {0} → {1}',
})

ENGLISH.update({
    '备份音频操作': 'Backup audio actions',
    '批量处理': 'Batch actions',
    '复制所有音频': 'Copy all audio',
    '快速另存为…': 'Quick save as…',
    '详细另存为…': 'Save as with options…',
    '还原音频元数据…': 'Restore audio metadata…',
    '删除音频…': 'Delete audio…',
    '选择歌单后，可用右上角三个点批量处理或管理歌单。': 'Use the three-dot menu to manage or process the selected playlist.',
    '最多重试次数': 'Maximum retries',
    '重试次数重置': 'Reset retry count',
    '不重置（直到手动）': 'Only on manual refresh',
    '每次进入会话': 'On each visit',
    '每 1 小时': 'After 1 hour',
    '每 24 小时': 'After 24 hours',
    '重试次数不含首次请求。按时间重置从最近一次失败算起，“重新获取”会立即重置。':
        'The first request does not count as a retry. Timed resets start at the last failure. Refresh resets the count immediately.',
    '自动更新只用于已有资料。对应 API 开启时，缺少的体验信息与封面仍会自动获取。体验 ID 随进入记录更新。':
        'Auto-update refreshes saved data. Missing details or artwork are fetched when the corresponding API is enabled. IDs follow the latest visit.',
    '等待 Roblox API 响应超时': 'The Roblox API request timed out',
    'HTTP {0}：{1}': 'HTTP {0}: {1}',
    'API 返回的 Universe ID 与会话记录不一致': 'The API returned a Universe ID that differs from this session',
    'API 返回的体验信息为空或与会话 ID 不匹配': 'The API returned missing details or a mismatched experience ID',
    '获取失败': 'Fetch failed',
    '获取失败：{0}': 'Fetch failed: {0}',
    '<p>获取失败：{0}</p>': '<p>Fetch failed: {0}</p>',
    '这个旧会话未记录具体失败原因': 'This older session has no saved failure details',
    '<p>已达到自动重试上限（{0} 次）。可手动重新获取。</p>': '<p>Automatic retry limit reached ({0}). Refresh to try again.</p>',
    '<p>自动重试间隔为 {0} 秒，限流时会延长。</p>': '<p>Retries wait {0} seconds or longer when the API applies a rate limit.</p>',
    '<p>可手动重新获取。</p>': '<p>Refresh to try again.</p>',
    '<p>等待获取缺少或已过期的体验资料…</p>': '<p>Waiting to fetch missing or expired experience data…</p>',
    '选择歌单颜色': 'Choose playlist color',
    '歌单已保存。': 'Playlist saved.',
    '解散此歌单？其中的音频仍会保留。': 'Dissolve this playlist? Its audio files will be kept.',
    '快速另存为歌单音频…': 'Quick save playlist audio…',
    '详细另存为歌单音频…': 'Save playlist audio with options…',
    '还原歌单音频的元数据…': 'Restore metadata for playlist audio…',
    '删除歌单音频…': 'Delete playlist audio…',
})

ENGLISH.update({
    '复制与导出': 'Copy & export',
    '启用高级复制': 'Enable advanced copy',
    '高级复制音频': 'Advanced audio copy',
    '重命名复制的音频': 'Rename copied audio',
    '复制 {0} 个音频；名称与标签设置只用于副本。': 'Copy {0} audio files. Names and tags apply to the copies.',
    '已复制 {0} 个文件': 'Copied {0} files',
    '请先选择要复制的音频。': 'Select audio to copy first.',
    '可在设置中的复制与导出重新显示此窗口。': 'Show this window again in Settings → Copy & export.',
    '请选择复制缓存之外的导出目录。': 'Choose an export folder outside the clipboard cache.',
    '音频没有封面时显示体验封面': 'Show experience artwork when audio has no cover',
    '启用后，程序会在备份完成后自动写入所选元数据。需要体验资料的字段会在资料可用后补写。\n支持 MP3、Ogg Vorbis / Opus，仅修改新备份副本。':
        'Write the selected tags automatically after backup. Fields that need experience data are filled when it becomes available.\nSupports MP3 and Ogg Vorbis / Opus backup copies.',
})

ENGLISH.update({
    '历史加载范围（按时间）': 'History range by date',
    '历史加载范围（按体验）': 'History range by experience',
    '最近 {0} 个体验': 'Last {0} experiences',
    '加载全部会话': 'Load all sessions',
    '全部会话': 'All sessions',
})

ENGLISH.update({
    '自定义': 'Custom',
    '倍速': 'Speed',
    '随速变调': 'Link pitch',
    '变调': 'Pitch',
    '上首': 'Prev',
    '滚轮调整 0.1×，按住 Shift 调整 0.01×，中键恢复 x1.0。': 'Scroll for 0.1× steps, hold Shift for 0.01× steps, or middle-click to reset.',
    '开启时倍速会改变音调，关闭时保留原音调。': 'On changes pitch with speed. Off preserves the original pitch.',
    '打开会话后自动统计占用': 'Automatically measure disk usage when opening history',
    '存储占用': 'Disk usage',
    '点击统计空间': 'Measure disk usage',
    '有未完成的文件操作，请刷新会话后再编辑歌单。': 'A file operation is pending. Refresh the session before editing playlists.',
})

ENGLISH.update({'播放模式': 'Playback mode', '顺序': 'In order', '按歌单顺序': 'Playlist order'})

ENGLISH.update({
    '格式转换': 'Format conversion',
    '不转换格式': 'Keep source format',
    '仅转换其他格式': 'Convert other formats only',
    '全部重新转换': 'Re-encode all files',
    '目标格式': 'Output format',
    '保留原有元数据与封面': 'Keep source tags and artwork',
    '仅转换其他格式时，已经是目标编码的文件保留原音频数据。': 'Files already using the target codec keep their audio bytes in Convert other formats only mode.',
    '原标签无法完整读取': 'Some source tags could not be read',
    '无法打开转换后的音频。': 'Could not open the converted audio.',
    '转换后的封面未通过校验。': 'Artwork in the converted file failed verification.',
    '转换后的标签校验不一致：{0}': 'Converted tags differ on read-back: {0}',
    '目标格式无法完整迁移这些标签：{0}': 'The target format could not fully preserve these tags: {0}',
    '此版本的编码器无法写入目标格式。': 'This build cannot encode the selected output format.',
    '转换后的音频未通过格式、采样率或时长校验。': 'Converted audio failed format, sample-rate, or duration verification.',
    '源：{0}': 'Source: {0}',
    '输出：{0}': 'Output: {0}',
    '音频处理明细': 'Audio transfer details',
    '此处显示前 300 项，可导出完整明细。': 'Showing up to 300 entries. Export the report for all details.',
    '导出明细…': 'Export details…',
    '导出明细': 'Export details',
    '无法保存明细': 'Could not save the report',
    '生成 {0} / {1} 个文件 · {2} 项提示或错误': 'Produced {0} / {1} files · {2} warnings or errors',
})

ENGLISH.update({
    '输出目录：{0}': 'Output folder: {0}',
    '全部重新转换会再次编码已有的 MP3 或 Ogg Vorbis。': 'Re-encode all files also re-encodes existing MP3 or Ogg Vorbis audio.',
})
