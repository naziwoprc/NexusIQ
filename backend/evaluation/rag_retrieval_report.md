# NexusIQ policy RAG retrieval comparison (dev)

- Generated: 2027-01-01T11:32:30+00:00
- Dev set: evaluation/rag_dev_questions.json (20 questions: 10 answerable, 10 unanswerable)
- Corpus: 10 policy docs in 5 topics × EN/FA, 40 chunks
- Embedding model: `intfloat/multilingual-e5-small` revision `614241f622f53c4eeff9890bdc4f31cfecc418b3` (dim 384, device cpu)
- Prefixes: `query: ` for queries, `passage: ` for passages
- Top-k: 4
- Feature hashing was not used; the embedding method is a real local multilingual model.
- Thresholds for negative abstention were tuned on this dev set only; the user-written 10-question holdout was not used.

## Summary

| Method | Pos Recall@k | Pos MRR | Pos nDCG | Cross Recall@k | Cross MRR | Neg abstain | Pos answered | ROC-AUC | Avg ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| bm25 | 0.6000 | 0.5000 | 0.5262 | 0.0000 | 0.0000 | 1.0000 (thr 0.3659) | 0.6000 | 0.6000 | 0.1 |
| embedding | 1.0000 | 0.9500 | 0.9631 | 1.0000 | 0.8750 | 0.9000 (thr 0.8617) | 0.5000 | 0.6300 | 20.0 |
| hybrid | 1.0000 | 0.9500 | 0.9631 | 1.0000 | 0.8750 | 0.9000 (thr 0.5784) | 0.6000 | 0.5900 | 18.5 |

## Cross-lingual retrieval by direction

| Method | Direction | n | Recall@k | MRR | nDCG |
| --- | --- | ---: | ---: | ---: | ---: |
| bm25 | en->fa | 2 | 0.0000 | 0.0000 | 0.0000 |
| bm25 | fa->en | 2 | 0.0000 | 0.0000 | 0.0000 |
| embedding | en->fa | 2 | 1.0000 | 0.7500 | 0.8155 |
| embedding | fa->en | 2 | 1.0000 | 1.0000 | 1.0000 |
| hybrid | en->fa | 2 | 1.0000 | 0.7500 | 0.8155 |
| hybrid | fa->en | 2 | 1.0000 | 1.0000 | 1.0000 |

## Answerable dev questions

| ID | Lang | Target | Type | Question | Expected | BM25 rank | Embedding rank | Hybrid rank |
| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: |
| D01 | en | fa | policy | How long does standard delivery take after dispatch? | shipping/delivery-times (fa) | MISS | 2 | 2 |
| D02 | en | same | policy | How many calendar days do customers have to return an item afte… | returns/return-window (en) | 1 | 1 | 1 |
| D03 | en | same | policy | What is the warranty period for laptops and monitors? | warranty/coverage-period (en) | 1 | 1 | 1 |
| D04 | en | same | hybrid | Under the shipping policy, how many completed June 2026 orders … | shipping/free-shipping (en) | 2 | 1 | 1 |
| D05 | en | fa | policy | Is there a cancellation fee before shipment? | cancellations/cancellation-window (fa) | MISS | 1 | 1 |
| D06 | fa | same | policy | هزینه ارسال استاندارد برای هر سفارش چقدر است؟ | shipping/free-shipping (fa) | 1 | 1 | 1 |
| D07 | fa | en | policy | کالاهای شخصی‌سازی‌شده چه زمانی قابل لغو نیستند؟ | cancellations/non-cancellable (en) | MISS | 1 | 1 |
| D08 | fa | same | hybrid | طبق سیاست بازپرداخت، چه سهمی از بازپرداخت‌های تأییدشده ژوئن ۲۰۲… | refunds/processing-time (fa) | 1 | 1 | 1 |
| D09 | fa | en | policy | اگر کالا آسیب‌دیده باشد، هزینه ارسال بازگشت بر عهده کیست؟ | returns/return-shipping (en) | MISS | 1 | 1 |
| D10 | fa | same | policy | بازپرداخت به چه روشی انجام می‌شود؟ | refunds/refund-method (fa) | 2 | 1 | 1 |

## Unanswerable dev questions (near-topic negatives)

| ID | Lang | Near topic | Question | BM25 conf / abstain | Embedding conf / abstain | Hybrid conf / abstain |
| --- | --- | --- | --- | --- | --- | --- |
| D11 | en | shipping | Do you ship to Canada, and what is the international sh… | 0.2689 / ABSTAIN | 0.8561 / ABSTAIN | 0.5398 / ABSTAIN |
| D12 | en | returns | How much is the restocking fee for returning an opened … | 0.3086 / ABSTAIN | 0.8485 / ABSTAIN | 0.5439 / ABSTAIN |
| D13 | en | warranty | What is the extended warranty price for a gaming laptop? | 0.3123 / ABSTAIN | 0.8377 / ABSTAIN | 0.5750 / ABSTAIN |
| D14 | en | loyalty | How many loyalty points do I earn for a $100 purchase? | 0.1314 / ABSTAIN | 0.7883 / ABSTAIN | 0.4467 / ABSTAIN |
| D15 | en | payments | Can I pay for an order with cryptocurrency? | 0.3562 / ABSTAIN | 0.7979 / ABSTAIN | 0.5771 / ABSTAIN |
| D16 | fa | shipping | آیا ارسال بین‌المللی به آلمان انجام می‌دهید؟ | 0.2479 / ABSTAIN | 0.8039 / ABSTAIN | 0.4753 / ABSTAIN |
| D17 | fa | returns | آیا می‌توانم کالای بازشده را به فروشگاه حضوری برگردانم؟ | 0.2623 / ABSTAIN | 0.8771 / ANSWER | 0.5482 / ABSTAIN |
| D18 | fa | warranty | برای گارانتی تمدیدشده لپ‌تاپ گیمینگ چه مبلغی باید پرداخ… | 0.3644 / ABSTAIN | 0.8553 / ABSTAIN | 0.6098 / ANSWER |
| D19 | fa | loyalty | چند امتیاز باشگاه مشتریان برای خرید ۱۰۰ دلاری دریافت می… | 0.1098 / ABSTAIN | 0.8203 / ABSTAIN | 0.4650 / ABSTAIN |
| D20 | fa | payments | آیا می‌توانم سفارش را با بیت‌کوین پرداخت کنم؟ | 0.3164 / ABSTAIN | 0.8359 / ABSTAIN | 0.5156 / ABSTAIN |

## Notes

- BM25 is lexical and cannot match a Persian query to an English document (or vice versa); the cross-lingual direction table isolates that limitation by restricting candidates to the opposite language.
- The hybrid method ranks with Reciprocal Rank Fusion (k=60); its abstention confidence is the average of the top fused chunk's normalised BM25 score and its E5 cosine similarity.
- Negative scores and thresholds are dev-only diagnostics. A high ROC-AUC does not mean the system answers correctly; it only shows how separable answerable and unanswerable queries were on this dev set.
- The holdout must be evaluated once after the retriever choice and thresholds are frozen.
