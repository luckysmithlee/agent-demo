"""在内存中为三条协会规则建立 TF-IDF 索引。"""

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

documents = [
    {"doc_id": "club_rule_2026", "text": "活动预算超过 3000 元需要二次审批。"},
    {"doc_id": "room_a201", "text": "A201 场地容量为 120 人。"},
    {"doc_id": "poster_review", "text": "宣传海报发布前需要负责人审核。"},
]

# 中文句子通常不以空格分词。字符二元组能让「预算审批」匹配分开出现的「预算」和「审批」。
vectorizer = TfidfVectorizer(analyzer="char", ngram_range=(2, 2))
matrix = vectorizer.fit_transform([document["text"] for document in documents])


def search(query: str, k: int = 2) -> list[dict]:
    """在同一词表中转换查询，按分数从高到低返回至多 k 条文档。k 小于等于零时返回空列表。"""
    query_vector = vectorizer.transform([query])
    scores = cosine_similarity(query_vector, matrix)[0]
    indices = (-scores).argsort(kind="stable")[: max(k, 0)]
    return [{**documents[i], "score": float(scores[i])} for i in indices]


if __name__ == "__main__":
    print(search("预算审批"))
