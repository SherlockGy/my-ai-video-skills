# 画风卡与画风母图

画风卡是画风的唯一依据，放在场景目录的 `资产/画风卡.md`。使用项目级资产时放在项目级的 `资产/画风卡.md`，各场景共用。生图提示词和视频提示词都原样引用其中的固定句，不临场改写。

画风卡是文字资产，不分版本文件，状态写在文件头，用 `doc set-status --doc 画风卡` 修改。建立和每次修改都要用户确认，改动要点用 `clarify add` 记下。用户已有画风卡时，把内容复制进本场的 `资产/画风卡.md`，只补充本场新角色的造型一节。

## 画风的三层

目标画风由三层组成，每层有各自的标准，分开描述。

| 层 | 范围 | 标准 |
| --- | --- | --- |
| 造型层 | 角色的五官比例、脸型、头身比例 | 以脸部定妆为准。按画风类别，是经过设计的风格化五官，或真人比例的理想化五官 |
| 材质镜头层 | 皮肤着色、头发、衣料、金属、场景、光线、景深 | 写实，细节精致。皮肤和光线的要求按画风类别 |
| 表演层 | 表情和动作 | 自然。强度按画风卡里的表演强度档位。表情变化时五官仍保持造型层的比例 |

描述画风时只写每一层各自是什么。不使用「介于真人和 CG 之间」「半写实」这类中间态的说法，模型会倒向其中一端。

## 画风类别

建立画风卡时先确定类别，由用户确认。用户给了目标质感的参考视频或图片时，按下表对照判断；判断不了时，两类各出一张脸部定妆让用户选。

| 项 | 游戏 CG | AI 数字人 |
| --- | --- | --- |
| 一句话 | 高规格 3D 游戏过场里的角色 | 完美无瑕、接近照片质感的虚拟偶像 |
| 五官 | 经过设计的风格化比例：眼睛大而清亮，鼻子小而简化，面颊饱满圆润 | 真人比例：自然大小的杏眼，浅色虹膜边缘清晰、带水光，鼻子精致挺直，下颌小巧 |
| 皮肤 | 有散射和柔和过渡的 CG 着色 | 冷白偏粉、均匀无瑕，没有毛孔、斑点和纹理，带精修过的柔光 |
| 头发 | 发丝级细节和边光 | 写实的细发丝，带少量碎发 |
| 光线 | 场景可以有硬光，面部用柔和包裹的主光 | 高调、低反差、几乎没有阴影的柔光 |
| 画风母图看什么 | 体积、不同材料的受光，再看色温 | 皮肤有没有毛孔和纹理、虹膜清晰度、光线反差 |

## 表演强度

表演强度分两档，写进画风卡，生图和视频都按同一档。

| 档位 | 含义 |
| --- | --- |
| 外放 | 情绪做足，五官可以大幅变化，例如张嘴大笑、皱鼻、怒吼 |
| 收敛 | 底色是清冷从容的样子，情绪一眼能读出来但收着演，峰值一闪即收，回到好看的定格 |

两档都守住下面几条，这是角色在任何一帧都好看的底线：

- 一次只让一两个部位主导表情，其余部位保持原样。
- 眼睛始终睁着、有神，不闭死，也不瞪到露出整圈眼白。
- 下颌线、唇形和脸型不变形。张嘴最多到中等，只露上排牙。
- 表情带偏头、低头、侧转这类角度和不对称的动势，不做正脸、居中、左右对称的拉满表情。

默认外放。用户觉得表情用力过猛或说要清冷的感觉时，按 [panel-board.md](panel-board.md) 的「两档对照」各做一组让用户选。

## 画风母图

项目没有已认可的画风基准图时先选定一张。

1. 从已认可的图或源片里，挑能同时看清脸部建模、头发、服装和布光的帧。
2. 逐项记录观察结果：脸部曲面、眼睛反光、发束和边光、皮肤散射、织物粗糙度、光向。
3. 按画风类别表里「画风母图看什么」一行重点观察。
4. 母图来自夜景时，可以只引用它的脸部渲染和织物观感，由当前场景的空景决定光照。

## 建立画风卡

对照画风母图和每个角色的脸部基准图，填写下面的模板。角色造型一节逐项写观察到的具体特征，不写评价性的词。

脸部基准图按下面的顺序取第一个存在的：

1. 资产台账里该角色造型的脸部定妆，状态是先验或已确认。
2. 用户为该角色指定的原始脸部参考，必须已是先验资产。

用第 2 种建立画风卡后，脸部定妆在步骤 3B 用这份画风卡的固定句生成。脸部定妆确认后，把「基准图」改成它，对照它核对造型一节的描述，有改动时经用户确认并用 `clarify add` 记下。两种都没有时，停下来请用户提供原始脸部参考。

```markdown
# 画风卡：{编号} {名称}

状态：{由命令写入}

画风类别：{游戏 CG 或 AI 数字人}

表演强度：{外放或收敛}

画风母图：{资产名@版本}

## 角色造型：{角色名}，{造型名}

基准图：{脸部基准图的资产名@版本}

- 眼：{大小、形状、间距、虹膜颜色与高光}
- 鼻：{鼻梁与鼻翼的简化程度、大小}
- 嘴：{宽度、唇形、唇色}
- 脸型与面颊：{轮廓、面颊饱满程度、明暗过渡}
- 肤质：{光滑程度、散射、可见纹理的程度}
- 年龄感：{角色设计的年龄感}
- 标志特征：{耳型、发色、配饰等}

## 材质镜头

- 头发：{发丝级细节、边光}
- 衣料与金属：{纹理尺度、粗糙度、反光}
- 场景与光：{写实程度、景深}

## 固定句

### 生图用

{见下方「固定句的写法」，按画风类别取}

### 视频用

- 画风开场句：
- 角色造型句（{角色名}）：
- 面部光线句：
- 表演强度句：

## 漂移判据

{见下方「漂移判据」，按画风类别取，按角色补充具体项}
```

## 固定句的写法

花括号里的五官描述按该角色的造型一节改写，其余文字不改。视频用固定句为英文，H3 的提示词用英文书写。

### 游戏 CG

生图用：

~~~text
画面是高规格 3D 游戏过场动画。角色的脸是经过设计的造型：{眼、鼻、嘴、面颊的要点}。皮肤着色、发丝、衣料和金属按真实材质渲染，场景、光线和景深按电影镜头处理。
角色的五官比例和脸型以图 {脸部定妆编号} 为准。表情变化时保持这套五官比例和饱满柔和的面颊。
~~~

视频用：

~~~text
画风开场句：
The target video is a high-end 3D CG game cinematic. The character has a designed, stylized face, while skin shading, hair strands, fabric, metal, the set, lighting, and depth of field are rendered with realistic detail.

角色造型句：
{She/He} keeps the designed facial proportions of <Picture {N}>: {large clear eyes with bright irises, a small soft nose, a small neat mouth, and smooth rounded cheeks with gentle shading}.

面部光线句：
Soft, wrapping key light falls on {her/his} face with gentle shadow transitions.
~~~

- 场景可以有硬光和清晰投影，人物面部的主光始终用面部光线句描述。强侧光、鼻梁高光和下颌重阴影会把脸塑造成真人演员的骨相。

### AI 数字人

生图用：

~~~text
画面是完美无瑕的 AI 数字人，接近照片质感的虚拟偶像。角色是真人五官比例：{眼、鼻、嘴、脸型的要点}。皮肤冷白偏粉、均匀无瑕，没有毛孔、斑点和纹理，带精修过的柔光；浅色虹膜边缘清晰、带水光；头发是写实的细发丝，带少量碎发。光线高调、低反差，几乎没有阴影。
角色的五官比例和脸型以图 {脸部定妆编号} 为准。表情变化时保持这套五官比例和无瑕的皮肤。
~~~

视频用：

~~~text
画风开场句：
The target video has the look of a flawless AI digital human, a virtual idol rendered close to photographic quality: the skin stays flawless cool porcelain pink-white with no pores, blemishes or texture and a soft retouched glow, the light irises stay crisp and glossy, the hair moves as realistic fine strands with a few flyaways, and the high-key, very soft, almost shadowless beauty light never changes.

角色造型句：
{She/He} keeps the real human facial proportions of <Picture {N}>: {natural-size almond eyes with light irises and a crisp limbal ring, a delicate straight nose, soft glossy lips, and a small V-shaped jaw}.

面部光线句：
High-key, very soft frontal beauty light wraps {her/his} face with almost no shadows.
~~~

### 表演强度句

视频提示词在画风开场句之后接这一句。按档位和这一段有没有接表情板，四句取一句；`{表情板编号}` 填视频提示词里表情板的图号。收敛档在资产阶段一定会做表情板，但兜底路线、或某一段没有大幅表情时，这一段可能不接表情板，这时用「没有表情板」的句子。

~~~text
外放，接了表情板：
Each emotion reaches the strength shown in <Picture {表情板编号}>: one or two features lead it while {her/his} eyes stay open with life and {her/his} jaw line and lip shape stay intact.

外放，没有表情板：
Each emotion is played out fully: one or two features lead it while {her/his} eyes stay open with life and {her/his} jaw line and lip shape stay intact.

收敛，接了表情板：
In every shot {her/his} base state is a cool, composed beauty. Each emotion is clearly readable at the restrained strength of <Picture {表情板编号}>: one or two features lead it, the peak lasts only a moment and settles into a beautiful hold; {her/his} eyes never squeeze shut or bulge, and {her/his} jaw line and lip shape stay intact.

收敛，没有表情板：
In every shot {her/his} base state is a cool, composed beauty. Each emotion is clearly readable but played with restraint: one or two features lead it, the peak lasts only a moment and settles into a beautiful hold; {her/his} eyes never squeeze shut or bulge, and {her/his} jaw line and lip shape stay intact.
~~~

### 两类共用

- 镜头里能看清服装材质时，生图提示词在固定句后补一句材质句：`服装用与材质参考一致的 {面料、金属、纱或皮革}，让漫反射、细高光、粗糙度和透光分别可辨。`
- 光向、色温和时间不写进固定句，按每个镜头的设定单独写。

## 同场角色造型不同时

同一场戏里有造型层不同的角色，例如按真人比例设计的角色与风格化角色同场：

- 画风卡里每个角色各写一节造型和各自的角色造型句，分别以各自的脸部定妆为准。
- 画风开场句改用下面这一句，不对全体角色的脸做统一描述：

~~~text
The target video is a high-end 3D CG game cinematic with realistic skin shading, hair strands, fabric, metal, set, lighting, and depth of field. Each character keeps the facial design of their own reference image.
~~~

- 生图时在固定句后逐个声明：`{角色} 的皮肤、脸部比例和发型以图 {编号} 的定妆为准。`
- 验收和质检时每个角色分别对照自己的脸部定妆，检查造型是否被另一个角色带偏。

## 用词规则

| 场合 | 不使用的词 | 改用 |
| --- | --- | --- |
| 描述画风，两类都适用 | 介于真人和 CG 之间、半写实 | 所选类别的固定句 |
| 描述画风，游戏 CG | 真人实拍、真人感、live-action、photorealistic person、real actress、卡通、二次元、anime、cartoon、cel-shaded | 游戏 CG 的固定句 |
| 描述画风，AI 数字人 | 把整体画风说成真人：真人照片、真人感、cosplay、live-action、real person、real actress；要求皮肤出现毛孔或纹理的写法；把画风推向插画：游戏 CG、game art、风格化、stylized、大眼、放大眼睛、anime、illustration、painting | AI 数字人的固定句。「真人比例」「real human facial proportions」只用来描述五官比例 |
| 描述表演 | 单独使用的克制、收敛、夸张、restrained、exaggerated | 表演强度句，加上分镜表里具体的五官动作 |
| 修正偏差 | 更卡通、更写实、磨皮 | 指出偏离的具体五官或光影项，以脸部定妆为参考重做或局部编辑 |

## 漂移判据

验收图像和质检视频时，把画面与脸部定妆放到相近显示尺度并排比较。出现所选类别下的任一现象即判定画风偏离。

游戏 CG：

| 偏向真人 | 偏向卡通 |
| --- | --- |
| 眼睛变窄，眼皮压低 | 眼睛被放大，虹膜细节变成色块 |
| 眼窝和眼下阴影加重，眼周妆影变重 | 皮肤成为没有散射和过渡的平涂，或呈塑料感 |
| 鼻梁和鼻翼结构变立体，鼻梁高光变强 | 头发成块，看不到发丝 |
| 嘴角横向拉开变宽，鼻唇沟和嘴周阴影明显 | 衣料纹理和金属反光被简化 |
| 下颌阴影变硬，侧光把脸打出骨相 | 轮廓出现描边感 |
| 皮肤出现明显毛孔和细纹 | 颜色饱和度升高，明暗层次减少 |
| 整体年龄感比角色设计更大 | 场景被简化成插画感 |

AI 数字人：

| 偏向普通真人照片 | 偏向插画或游戏立绘 |
| --- | --- |
| 皮肤出现毛孔、细纹、斑点或摄影噪点 | 眼睛被放大成动漫比例，虹膜变成色块 |
| 肤色发黄、发暗或不均匀 | 皮肤有厚涂笔触或塑料感 |
| 脸上阴影加重，鼻梁、下颌出现骨相 | 头发成块，有绘画感 |
| 光线反差变大，出现明显的侧光和投影 | 色调偏暖偏橙、饱和度升高 |
| 整体年龄感比角色设计更大 | 整体像游戏宣传图或手绘立绘 |

两类共同：表情幅度最大的画面和说话的画面最容易偏离，必须检查这两类。表情违反「表演强度」一节的底线时，同样判定偏离。

## 验收

- 画风母图：能同时看清脸、头发、服装和布光，观察记录已写入画风卡。
- 画风卡：
  - 画风类别和表演强度已填写并经用户确认。
  - 每个出镜角色都有造型一节，每项写的是可观察的具体特征。
  - 固定句按所选类别取，已按角色填好，表演强度句按档位取。
  - 全文没有用词规则里列出的词。
- 画风卡作为一项新资产，由用户确认后生效。
