/* 陪伴ASMR · 零依赖全局模糊搜索引擎 (AsmrSearchEngine)
 *
 * 多层融合打分（< 2ms 检索全量 83+ 配置/预设/面板）：
 *   1. 中文精确 / 前缀 / 子串（标题、分组、说明）
 *   2. 英文键名与点分路径（如 deesser_strength / binaural.deesser_strength）
 *   3. 完整拼音（支持空格分词 "shuang er" 与连写 "shuanger"）+ 拼音首字母（se / zm / xt / fm）
 *   4. 双向同义词与口语别名（齿音、防惊醒、壁炉、贴胸、断点续传、陪伴小屋等）
 *   5. 多词联合检索（如 "xt bpm" / "雨 字幕"）与全命中加权
 *   6. 字符子序列 & 1 字符拼写容错（Damerau-Levenshtein <= 1，如 "deser" / "binaurl"）
 *   7. 安全高亮渲染 (<mark>) + 匹配原因标签
 */
"use strict";
(() => {
  // Compact runtime CJK-to-Pinyin table covering domain & general Chinese characters
  const PINYIN_GROUPS = {
    a: "啊阿",
    ai: "爱矮碍艾",
    an: "安按暗案岸",
    ao: "傲奥熬",
    ba: "八把吧巴拔",
    bai: "白百摆败",
    ban: "半版班伴办般",
    bang: "帮绑榜棒",
    bao: "保包报抱爆宝薄饱暴",
    bei: "倍备背被北贝杯悲",
    ben: "本奔笨",
    bi: "比必避壁笔毕闭",
    bian: "编变边便辨",
    biao: "标表",
    bie: "别",
    bin: "宾滨",
    bing: "并冰兵病",
    bo: "波播博拨泊薄搏剥",
    bu: "不部步布补捕",
    cai: "采彩材才菜",
    can: "参残餐",
    cang: "藏仓苍",
    cao: "草操槽",
    ce: "测侧策册",
    ceng: "层曾",
    cha: "查差插茶察",
    chai: "柴拆",
    chan: "产颤缠",
    chang: "长常场唱畅厂",
    chao: "超朝潮吵炒",
    che: "彻撤车",
    chen: "沉晨尘衬陈",
    cheng: "成程称承城澄",
    chi: "齿持迟尺吃池",
    chong: "重充冲宠",
    chou: "抽愁稠",
    chu: "出初处除储触搐",
    chuan: "传穿串喘",
    chuang: "窗创床",
    chui: "吹垂锤",
    chun: "春纯唇",
    ci: "次词刺磁此辞",
    cong: "从聪葱",
    cu: "粗促簇",
    cui: "催翠脆",
    cun: "存寸村",
    cuo: "错措搓",
    da: "大打达答搭",
    dai: "带待代袋戴",
    dan: "单淡但弹担蛋",
    dang: "当挡档荡",
    dao: "导到道倒岛",
    de: "的得德",
    deng: "等登灯凳",
    di: "低底地滴第递抵",
    dian: "点电典垫巅店",
    diao: "调掉雕吊",
    die: "叠蝶迭",
    ding: "定顶订盯",
    dong: "动冬东懂洞",
    dou: "都斗抖豆",
    du: "度独读堵杜",
    duan: "段断短端",
    dui: "对队堆",
    dun: "顿盾蹲",
    duo: "多朵躲堕",
    e: "额俄鹅恶",
    en: "恩",
    er: "耳二儿尔而",
    fa: "发法罚乏",
    fan: "范反返繁翻泛",
    fang: "方放防房仿访",
    fei: "非飞费废肥",
    fen: "分粉氛份纷",
    feng: "风峰封丰缝蜂",
    fou: "否",
    fu: "副复附覆富幅扶抚服浮父福符俯",
    gai: "改概盖该",
    gan: "感干甘敢杆",
    gang: "刚港纲钢",
    gao: "高告稿膏",
    ge: "格个各歌隔割",
    gei: "给",
    gen: "跟根",
    geng: "更梗耕",
    gong: "工功共公宫供拱",
    gou: "构够购沟钩",
    gu: "固古故鼓骨谷顾估",
    gua: "挂刮寡",
    guai: "乖怪拐",
    guan: "关观管贯馆惯灌",
    guang: "光广逛",
    gui: "规归轨贵硅桂",
    gun: "滚棍",
    guo: "过果国锅裹",
    ha: "哈",
    hai: "海孩害还",
    han: "含寒汉涵喊焊",
    hang: "行航",
    hao: "号好毫耗豪",
    he: "和合核河盒荷喝贺",
    hei: "黑嘿",
    hen: "很狠痕",
    heng: "横恒衡",
    hong: "哄红宏洪烘虹轰",
    hou: "后厚候喉",
    hu: "呼护互湖户弧糊胡虎",
    hua: "画化话花滑划华",
    huai: "怀坏徊",
    huan: "缓换环欢唤幻还",
    huang: "黄晃荒慌皇",
    hui: "回会恢绘汇辉悔惠慧",
    hun: "混浑婚魂",
    huo: "火活或获货伙",
    ji: "级基机极集记计即及际击剂技既季寂寄己急激绩辑继",
    jia: "加家架佳假夹价驾",
    jian: "间检简建件健兼减剪坚尖渐溅鉴键见",
    jiang: "降讲将奖江浆疆",
    jiao: "交焦角较教叫娇浇胶脚",
    jie: "节接界解结借阶介届截揭洁",
    jin: "近进紧尽金仅今劲巾浸禁",
    jing: "景静镜精经境径惊敬净晶颈",
    jiu: "久就旧救究纠酒",
    ju: "距句剧具局居聚举拒拘",
    juan: "卷倦娟绢",
    jue: "角绝觉决掘爵",
    jun: "均君军峻俊",
    ka: "卡咔咖",
    kai: "开凯慨",
    kan: "看刊勘坎",
    kang: "抗康慷",
    kao: "烤靠考拷",
    ke: "可颗客克刻科课壳",
    ken: "肯恳啃",
    kong: "空控孔恐",
    kou: "口扣抠",
    ku: "库苦酷哭枯",
    kua: "跨夸垮",
    kuai: "快块筷",
    kuan: "宽款",
    kuang: "框况矿狂旷",
    kui: "馈亏愧溃窥",
    kun: "困昆捆",
    kuo: "扩括阔廓",
    la: "拉啦落腊辣",
    lai: "来赖莱",
    lan: "蓝栏览兰懒拦滥",
    lang: "朗浪廊狼",
    lao: "老劳牢捞",
    le: "乐了",
    lei: "类累雷蕾泪",
    leng: "冷棱",
    li: "粒理力立离里例利历励丽礼黎",
    lian: "联连链帘廉怜恋练脸",
    liang: "量亮凉两良粮梁",
    liao: "聊料疗辽寥",
    lie: "列烈裂猎",
    lin: "临林淋邻鳞",
    ling: "灵零领铃令凌岭",
    liu: "流留六柳溜硫",
    long: "龙笼隆拢胧",
    lou: "漏楼露",
    lu: "录路炉露陆鲁卢滤绿",
    luan: "乱卵",
    lun: "轮论伦",
    luo: "落络罗逻螺洛",
    lv: "率滤绿旅律履缕",
    lve: "略掠",
    ma: "码马吗妈麻",
    mai: "麦脉买卖埋迈",
    man: "慢满漫曼瞒",
    mang: "忙茫盲芒",
    mao: "冒毛帽猫贸锚",
    me: "么",
    mei: "每美媒枚梅眉妹",
    men: "门们闷",
    meng: "梦蒙萌猛朦",
    mi: "密秘米迷觅谧弥",
    mian: "面眠免棉绵缅",
    miao: "秒描妙庙苗瞄",
    mie: "灭蔑",
    min: "敏民悯",
    ming: "明名命鸣铭",
    mo: "模默磨摩摸末墨膜莫",
    mou: "某谋",
    mu: "幕目木母暮慕牧",
    na: "那拿纳呐哪",
    nai: "耐乃奶奈",
    nan: "南难男",
    nao: "脑闹恼",
    ne: "呢",
    nei: "内",
    nen: "嫩",
    neng: "能",
    ni: "你拟泥尼逆",
    nian: "年念粘黏",
    niang: "娘酿",
    niao: "鸟尿",
    nie: "捏涅",
    nin: "您",
    ning: "宁凝拧",
    niu: "扭牛纽",
    nong: "浓农弄",
    nu: "努怒奴",
    nuan: "暖",
    nuo: "诺挪懦",
    nv: "女",
    o: "哦",
    ou: "偶欧藕鸥",
    pa: "啪怕爬趴帕",
    pai: "拍排派牌徘",
    pan: "畔盘判攀盼",
    pang: "旁庞胖",
    pao: "泡跑抛炮袍",
    pei: "配陪佩培赔沛",
    pen: "喷盆",
    peng: "碰朋棚澎蓬鹏",
    pi: "噼批匹疲皮脾譬",
    pian: "片偏篇骗",
    piao: "漂飘票瓢",
    pie: "撇瞥",
    pin: "频品拼贫聘",
    ping: "平屏评瓶凭坪",
    po: "泊破坡颇迫魄",
    pu: "普铺谱扑朴瀑",
    qi: "启气器期起奇齐其企契弃棋欺漆祈",
    qia: "恰掐洽",
    qian: "前嵌千浅潜牵签迁钱铅",
    qiang: "强腔墙抢枪",
    qiao: "巧悄敲桥翘窍",
    qie: "切且怯窃",
    qin: "亲侵勤寝琴",
    qing: "轻清请情晴倾庆擎青",
    qiong: "穹穷琼",
    qiu: "求球秋丘",
    qu: "区去取曲趋趣驱",
    quan: "全圈权泉劝",
    que: "确缺却雀",
    qun: "群裙",
    ran: "染然燃",
    rang: "让壤嚷",
    rao: "扰绕饶",
    re: "热惹",
    ren: "人任认忍韧仁",
    reng: "仍扔",
    ri: "日",
    rong: "容融溶绒荣",
    rou: "柔揉肉",
    ru: "入如褥乳儒",
    ruan: "软",
    rui: "锐瑞蕊",
    run: "润闰",
    ruo: "弱若",
    sa: "撒洒萨",
    sai: "赛塞腮",
    san: "三散伞",
    sang: "嗓桑丧",
    sao: "扫骚嫂",
    se: "色涩瑟",
    sen: "森",
    sha: "沙纱杀傻刹",
    shai: "筛晒",
    shan: "闪删善山扇衫",
    shang: "上商尚赏伤",
    shao: "烧少稍哨勺",
    she: "设社舍摄射涉",
    shen: "深身申审慎伸神甚",
    sheng: "声生升省胜圣剩",
    shi: "时视式示实使始室试适释食十史事势世是师诗湿石识",
    shou: "首手收受售守寿瘦",
    shu: "数输书属术束舒疏熟暑曙竖",
    shua: "刷耍",
    shuai: "衰率摔",
    shuan: "栓拴",
    shuang: "双爽霜",
    shui: "睡水谁税",
    shun: "顺瞬吮",
    shuo: "说硕烁",
    si: "私丝思斯四似司死撕",
    song: "送松诵耸颂",
    sou: "搜嗽",
    su: "速素宿塑苏俗诉酥",
    suan: "算酸",
    sui: "随碎岁穗遂",
    sun: "损孙笋",
    suo: "缩所索锁梭",
    ta: "他她它塔踏塌",
    tai: "台态太抬泰苔",
    tan: "叹弹探坛坦谈毯炭",
    tang: "躺堂塘汤烫糖",
    tao: "套陶涛淘逃讨",
    te: "特",
    teng: "腾疼藤",
    ti: "提体题替梯踢剔",
    tian: "天添填甜田舔",
    tiao: "条调跳挑眺",
    tie: "贴铁帖",
    ting: "听停厅庭挺亭",
    tong: "通同统痛瞳童筒铜",
    tou: "头透偷投",
    tu: "图突途涂土吐兔",
    tuan: "团湍",
    tui: "推退褪腿",
    tun: "吞屯",
    tuo: "托拖脱妥拓椭",
    wa: "瓦挖哇",
    wai: "外歪",
    wan: "完晚万弯婉挽玩碗",
    wang: "网往望忘旺汪王",
    wei: "位微为维尾围危味未卫喂伟伪慰",
    wen: "温文稳问闻吻纹",
    weng: "翁嗡",
    wo: "我握卧窝涡",
    wu: "无务物雾屋午五舞误",
    xi: "细息吸系喜夕稀洗溪熄袭西隙悉析",
    xia: "下夏峡狭霞暇",
    xian: "显限线先现衔闲弦献仙县纤鲜险",
    xiang: "响像向想项详相香乡享箱翔",
    xiao: "小效消笑宵晓萧销霄",
    xie: "写协歇泄谐谢斜鞋些屑挟携",
    xin: "心新欣芯信辛薪",
    xing: "星形性行醒兴型幸杏",
    xiong: "胸雄熊兄",
    xiu: "休修秀袖锈嗅",
    xu: "续需须虚许序叙绪蓄嘘",
    xuan: "选渲悬宣旋绚轩",
    xue: "雪学血削穴",
    xun: "寻循训讯迅熏驯",
    ya: "压雅亚芽牙押呀哑",
    yan: "验延演言眼严研沿炎烟燕颜盐掩檐咽",
    yang: "样阳养央扬氧洋漾仰",
    yao: "要遥摇药耀腰邀咬钥",
    ye: "夜页业也叶液野",
    yi: "一以已译艺移意抑易依宜异忆仪衣遗益椅翼溢",
    yin: "音引隐阴银因印吟饮",
    ying: "应影硬映营盈迎英樱鹰",
    yong: "用永拥勇咏泳涌",
    you: "优有由游友右又犹幼悠幽",
    yu: "雨语预与余于宇域御愈愉欲浴渔玉羽育郁隅",
    yuan: "原元源远圆愿园缘援院",
    yue: "月越约跃阅悦乐",
    yun: "运云晕韵匀孕",
    za: "杂砸",
    zai: "在再载灾宰",
    zan: "暂赞咱攒",
    zang: "藏脏葬",
    zao: "噪早造澡燥灶糟",
    ze: "则择责泽",
    zen: "怎",
    zeng: "增赠憎",
    zha: "扎炸榨闸眨",
    zhai: "摘窄宅债",
    zhan: "展占站粘绽瞻",
    zhang: "张章掌涨障账仗",
    zhao: "照找招兆朝罩",
    zhe: "这者折遮哲着",
    zhen: "帧真针阵振震珍枕诊",
    zheng: "整正证政争征症睁蒸",
    zhi: "制值止质直知织置支旨智枝指志执致只址",
    zhong: "中重种终钟忠众肿衷",
    zhou: "周轴昼洲骤舟",
    zhu: "主注助逐柱驻筑珠祝竹煮",
    zhua: "抓",
    zhuan: "转专撰砖赚",
    zhuang: "状装撞庄壮妆",
    zhui: "追坠缀锥",
    zhun: "准谆",
    zhuo: "卓捉桌浊灼酌",
    zi: "字自资子姿紫滋仔",
    zong: "总棕纵综宗踪",
    zou: "走奏骤",
    zu: "组足阻祖族租",
    zuan: "钻",
    zui: "最嘴醉罪",
    zun: "尊遵",
    zuo: "作做左坐座昨琢",
  };

  let charMap = null;
  function getCharMap() {
    if (charMap) return charMap;
    charMap = Object.create(null);
    for (const [py, chars] of Object.entries(PINYIN_GROUPS)) {
      for (let i = 0; i < chars.length; i++) {
        if (!charMap[chars[i]]) charMap[chars[i]] = py;
      }
    }
    return charMap;
  }

  function escapeHTML(str) {
    return String(str ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[ch]));
  }

  function normalizeText(str) {
    return String(str ?? "").normalize("NFKC").toLowerCase();
  }

  function textToPinyin(text) {
    const map = getCharMap();
    const norm = normalizeText(text);
    const syllables = [];
    let initials = "";
    let buf = "";
    const flush = () => {
      if (!buf) return;
      syllables.push(buf);
      initials += buf[0];
      buf = "";
    };
    for (let i = 0; i < norm.length; i++) {
      const ch = norm[i];
      if ((ch >= "a" && ch <= "z") || (ch >= "0" && ch <= "9")) {
        buf += ch;
        continue;
      }
      flush();
      const py = map[ch];
      if (py) {
        syllables.push(py);
        initials += py[0];
      }
    }
    flush();
    return {
      full: syllables.join(" "),
      compact: syllables.join(""),
      initials,
    };
  }

  function isSubsequence(needle, haystack) {
    if (!needle || needle.length > haystack.length) return false;
    let ni = 0;
    for (let hi = 0; hi < haystack.length && ni < needle.length; hi++) {
      if (haystack[hi] === needle[ni]) ni++;
    }
    return ni === needle.length;
  }

  // Fast Damerau-Levenshtein distance <= 1 check for gentle typo tolerance
  function withinEditDistanceOne(a, b) {
    const la = a.length;
    const lb = b.length;
    if (Math.abs(la - lb) > 1) return false;
    if (a === b) return true;
    let i = 0;
    let j = 0;
    let edits = 0;
    while (i < la && j < lb) {
      if (a[i] === b[j]) {
        i++;
        j++;
        continue;
      }
      edits++;
      if (edits > 1) return false;
      // Check adjacent transposition
      if (i + 1 < la && j + 1 < lb && a[i] === b[j + 1] && a[i + 1] === b[j]) {
        i += 2;
        j += 2;
      } else if (la > lb) {
        i++;
      } else if (lb > la) {
        j++;
      } else {
        i++;
        j++;
      }
    }
    if (i < la || j < lb) edits++;
    return edits <= 1;
  }

  function compileEntry(entry) {
    const idLow = normalizeText(entry.id);
    const ekLow = normalizeText(entry.english_key);
    const titleLow = normalizeText(entry.title_zh);
    const descLow = normalizeText(entry.description_zh);
    const secLow = normalizeText(entry.section_title_zh);

    const runtimePy = textToPinyin(entry.title_zh);
    const pyFull = normalizeText(`${entry.pinyin_full || ""} ${runtimePy.full}`).trim();
    const pyFullCompact = pyFull.replace(/\s+/g, "");
    const initParts = normalizeText(`${entry.pinyin_initials || ""} ${runtimePy.initials}`)
      .split(/\s+/)
      .filter(Boolean);
    const initCompact = initParts.join("");
    const synonyms = Array.isArray(entry.synonyms)
      ? entry.synonyms.map((s) => normalizeText(s)).filter(Boolean)
      : [];
    const ekParts = ekLow.split(/[._-]+/).filter(Boolean);

    return {
      entry,
      idLow,
      ekLow,
      ekCompact: ekLow.replace(/[_-]/g, ""),
      idCompact: idLow.replace(/[._-]/g, ""),
      ekParts,
      titleLow,
      descLow,
      secLow,
      pyFull,
      pyFullCompact,
      initParts,
      initCompact,
      synonyms,
    };
  }

  function scoreToken(token, item) {
    const t = normalizeText(token);
    const tCompact = t.replace(/[_\-\s]/g, "");
    if (!tCompact) return { score: 0, fields: [] };

    let best = 0;
    const fields = [];
    const bump = (score, field) => {
      if (score > best) best = score;
      if (!fields.includes(field)) fields.push(field);
    };

    // 1. Exact ID / key / Chinese title
    if (t === item.idLow || t === item.ekLow || t === item.titleLow) {
      bump(1000, "exact");
    } else if (tCompact === item.ekCompact || tCompact === item.idCompact) {
      bump(930, "key");
    }

    // 2. Chinese title substring / prefix
    if (item.titleLow.includes(t)) {
      bump(item.titleLow.startsWith(t) ? 880 : 780, "title_zh");
    }

    // 3. English key substring / prefix
    if (item.ekLow.includes(t) || item.idLow.includes(t)) {
      bump(item.ekLow.startsWith(t) ? 810 : 700, "english_key");
    }

    // 4. Pinyin initials (exact token, prefix, or compact substring)
    if (item.initParts.includes(tCompact)) {
      bump(845, "pinyin_initials");
    } else if (item.initParts.some((tok) => tok.startsWith(tCompact))) {
      bump(720, "pinyin_initials");
    } else if (tCompact.length >= 2 && item.initCompact.includes(tCompact)) {
      bump(640, "pinyin_initials");
    }

    // 5. Full Pinyin (spaced & unspaced)
    if (item.pyFull.includes(t) || (tCompact.length >= 3 && item.pyFullCompact.includes(tCompact))) {
      bump(item.pyFullCompact.startsWith(tCompact) ? 760 : 680, "pinyin_full");
    }

    // 6. Synonyms & colloquial aliases
    for (const syn of item.synonyms) {
      if (t === syn) {
        bump(850, "synonym");
        break;
      }
      if (syn.includes(t) || (syn.length >= 2 && t.includes(syn))) {
        bump(660, "synonym");
      }
    }

    // 7. Section title & beginner hint description
    if (item.secLow.includes(t)) {
      bump(460, "section");
    }
    if (item.descLow.includes(t)) {
      bump(400, "description");
    }

    // 8. Typo tolerance (1-edit distance on key words/synonyms) + ordered subsequence
    if (best === 0 && tCompact.length >= 3) {
      const isAscii = /^[a-z0-9]+$/.test(tCompact);
      if (isAscii) {
        if (
          item.ekParts.some((p) => p.length >= 4 && withinEditDistanceOne(tCompact, p)) ||
          item.synonyms.some((s) => /^[a-z0-9]+$/.test(s) && s.length >= 4 && withinEditDistanceOne(tCompact, s))
        ) {
          bump(340, "fuzzy_typo");
        } else if (isSubsequence(tCompact, item.ekCompact)) {
          bump(280, "fuzzy_key");
        } else if (isSubsequence(tCompact, item.pyFullCompact)) {
          bump(230, "fuzzy_pinyin");
        }
      } else if (isSubsequence(tCompact, item.titleLow)) {
        bump(310, "fuzzy_zh");
      }
    }

    return { score: best, fields };
  }

  function highlightText(rawText, query) {
    const text = String(rawText ?? "");
    const tokens = normalizeText(query)
      .trim()
      .split(/[\s,，;；/]+/)
      .filter((t) => t.length >= 1)
      .sort((a, b) => b.length - a.length);
    if (!tokens.length) return escapeHTML(text);

    const low = normalizeText(text);
    const marks = new Array(text.length).fill(false);

    let anyDirect = false;
    for (const tok of tokens) {
      let from = 0;
      while (from < low.length) {
        const idx = low.indexOf(tok, from);
        if (idx === -1) break;
        anyDirect = true;
        for (let k = idx; k < idx + tok.length && k < marks.length; k++) {
          marks[k] = true;
        }
        from = idx + tok.length;
      }
    }

    // Subsequence highlight fallback for ASCII keys / CJK titles when no contiguous span matched
    if (!anyDirect && tokens.length === 1 && tokens[0].length >= 2) {
      const needle = tokens[0].replace(/[_-]/g, "");
      const positions = [];
      let ni = 0;
      for (let hi = 0; hi < low.length && ni < needle.length; hi++) {
        if (low[hi] === needle[ni]) {
          positions.push(hi);
          ni++;
        }
      }
      if (ni === needle.length) {
        for (const p of positions) marks[p] = true;
      }
    }

    let out = "";
    let inMark = false;
    for (let i = 0; i < text.length; i++) {
      if (marks[i] && !inMark) {
        out += "<mark>";
        inMark = true;
      } else if (!marks[i] && inMark) {
        out += "</mark>";
        inMark = false;
      }
      out += escapeHTML(text[i]);
    }
    if (inMark) out += "</mark>";
    return out;
  }

  const FIELD_LABELS = {
    exact: "精确命中",
    key: "键名匹配",
    title_zh: "名称匹配",
    english_key: "英文键名",
    pinyin_initials: "拼音首字母",
    pinyin_full: "全拼匹配",
    synonym: "同义词",
    section: "分类匹配",
    description: "说明命中",
    fuzzy_typo: "容错联想",
    fuzzy_key: "模糊键名",
    fuzzy_pinyin: "模糊拼音",
    fuzzy_zh: "模糊匹配",
  };

  function createEngine(entries) {
    let compiled = (entries || []).map(compileEntry);

    function setEntries(nextEntries) {
      if (!Array.isArray(nextEntries) || !nextEntries.length) return;
      // Merge with existing SSOT metadata so view/unit/labels are never lost
      const byId = new Map(compiled.map((c) => [c.entry.id, c.entry]));
      const merged = nextEntries.map((raw) => {
        const prev = byId.get(raw.id) || {};
        return { ...prev, ...raw };
      });
      // Ensure any offline-only entries not yet in server payload remain searchable
      const seen = new Set(merged.map((e) => e.id));
      for (const prev of byId.values()) {
        if (!seen.has(prev.id)) merged.push(prev);
      }
      compiled = merged.map(compileEntry);
    }

    function search(query, { kind = "all", limit = 30 } = {}) {
      const q = normalizeText(query).trim();
      const filtered =
        kind && kind !== "all"
          ? compiled.filter((c) => c.entry.kind === kind)
          : compiled;

      if (!q) {
        return filtered.slice(0, limit).map((c) => ({
          entry: c.entry,
          score: 100,
          matched_fields: ["all"],
          reasonLabel: c.entry.kind === "preset" ? "精选预设" : c.entry.kind === "panel" ? "工坊导航" : c.entry.section_title_zh,
        }));
      }

      const tokens = q.split(/[\s,，;；/]+/).filter(Boolean);
      const compactFull = q.replace(/\s+/g, "");
      const results = [];

      for (const item of filtered) {
        const tokenScores = [];
        const matchedAll = [];
        for (const tok of tokens) {
          const r = scoreToken(tok, item);
          if (r.score > 0) {
            tokenScores.push(r.score);
            for (const f of r.fields) {
              if (!matchedAll.includes(f)) matchedAll.push(f);
            }
          }
        }

        if (tokens.length > 1) {
          const fullRes = scoreToken(compactFull, item);
          if (fullRes.score > 0) {
            tokenScores.push(fullRes.score * 1.18);
            for (const f of fullRes.fields) {
              if (!matchedAll.includes(f)) matchedAll.push(f);
            }
          }
        }

        if (!tokenScores.length) continue;

        const matchedRatio = Math.min(1, tokenScores.length / tokens.length);
        let totalScore = tokenScores.reduce((a, b) => a + b, 0) * (0.65 + 0.35 * matchedRatio);
        if (matchedRatio >= 1 && tokens.length > 1) totalScore += 220;

        // Slight priority boost for direct settings & presets on exact tie with generic nav panels
        if (item.entry.kind === "preset") totalScore += 12;
        else if (item.entry.kind === "setting") totalScore += 4;

        const primaryField = matchedAll[0] || "fuzzy_key";
        results.push({
          entry: item.entry,
          score: Math.round(totalScore * 100) / 100,
          matched_fields: matchedAll,
          reasonLabel: FIELD_LABELS[primaryField] || "相关匹配",
        });
      }

      results.sort((a, b) => b.score - a.score || a.entry.id.localeCompare(b.entry.id));
      return results.slice(0, limit);
    }

    function counts() {
      let setting = 0;
      let preset = 0;
      let panel = 0;
      for (const c of compiled) {
        if (c.entry.kind === "setting") setting++;
        else if (c.entry.kind === "preset") preset++;
        else if (c.entry.kind === "panel") panel++;
      }
      return { all: compiled.length, setting, preset, panel };
    }

    return { search, setEntries, counts, highlightText, escapeHTML };
  }

  window.AsmrSearchEngine = {
    createEngine,
    highlightText,
    escapeHTML,
    textToPinyin,
    FIELD_LABELS,
  };
})();
