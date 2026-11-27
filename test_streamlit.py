# 环境验证脚本：确认 Streamlit 能正常运行
import streamlit as st

st.set_page_config(page_title="vocab-reader 环境自检", page_icon="✅")

st.title("vocab-reader 环境自检")
st.success("Streamlit 启动成功！")

st.subheader("已安装的核心依赖")
for pkg in ["streamlit", "requests", "nltk", "pandas"]:
    try:
        mod = __import__(pkg)
        ver = getattr(mod, "__version__", "未知")
        st.write(f"- **{pkg}** 版本: {ver}")
    except Exception as e:
        st.error(f"- {pkg} 导入失败: {e}")

st.subheader("NLTK 词形还原测试")
try:
    from nltk.stem import WordNetLemmatizer
    lm = WordNetLemmatizer()
    st.write(f"- `analysed` → `{lm.lemmatize('analysed', 'v')}`")
    st.write(f"- `went` → `{lm.lemmatize('went', 'v')}`")
    st.success("词形还原正常")
except Exception as e:
    st.error(f"NLTK 词形还原失败: {e}")
