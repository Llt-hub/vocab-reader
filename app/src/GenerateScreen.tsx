/** M2 的地盘：从词里生成短文。现在只是占位，先把入口和位置定下来。 */
import Placeholder from "./Placeholder";

export default function GenerateScreen() {
  return (
    <Placeholder
      title="生成短文"
      sub="从今天背过的词里挑几个，拼成一段能顺着读下去的短文——词在句子里出现一次，比单独记十次管用。"
      items={[
        "M2 计划：选词来源（今天背的 / 到期复习的 / 自己指定）",
        "档位沿用网页版三档，一次几分钱",
        "服务商 key 在「我的」里填，充两三块够用很久",
      ]}
    />
  );
}
