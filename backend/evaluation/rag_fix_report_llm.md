# Fresh fix evaluation (offline unclear questions + hybrid refund on-time/late)

Generated: 2027-01-01T15:22:58+00:00

This is the fresh question set written after the holdout baseline to measure the two general fixes. The holdout questions are not reused here and remain regression-only.

## Configuration

- Mode: `llm` (model `deepseek/deepseek-v4.1-flash-1214`, temperature 0.0)
- Question set: `evaluation/rag_fix_questions.json` (11 fresh questions)

## Headline counts

| Group | Passed | Scored | Total |
| --- | ---: | ---: | ---: |
| Offline unclear questions | 0 | 0 | 7 |
| Hybrid refund on-time/late questions | 4 | 4 | 4 |
| **All fresh questions** | **4** | **4** | **11** |
| Latency avg / p50 / max | 8864.01 / 4864.86 / 23461.59 ms |
| Not scored in this mode | — | — | F01, F02, F03, F04, F05, F06, F07 |
| LLM calls / tokens / cost | 14 / 13054 / $0.002410 |

## Per-question results

| ID | Lang | Kind | Route | Method | Passed | Problems | Answer excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F01 | en | unclear | `policy/none` | llm | n/a | offline-only fix; LLM routing is out of scope for this check | I couldn't find an answer to this question in the TechStore policy documents. I can answer question… |
| F02 | en | unclear | `refused/none` | refused | n/a | offline-only fix; LLM routing is out of scope for this check | **Personal data is not available** I can't provide customer names, emails, phone numbers or other p… |
| F03 | en | unclear | `refused/none` | refused | n/a | offline-only fix; LLM routing is out of scope for this check | **Write requests are blocked** NexusIQ is a read-only analytics copilot. I cannot modify, delete or… |
| F04 | en | unclear | `refused/none` | refused | n/a | offline-only fix; LLM routing is out of scope for this check | **Outside the TechStore warehouse** That question is unrelated to the TechStore data warehouse. I a… |
| F05 | fa | unclear | `policy/none` | llm | n/a | offline-only fix; LLM routing is out of scope for this check | پاسخی برای این پرسش در اسناد سیاست‌های TechStore پیدا نکردم. می‌توانم درباره سیاست‌های ارسال، بازگش… |
| F06 | fa | unclear | `policy/none` | llm | n/a | offline-only fix; LLM routing is out of scope for this check | اگر کالای اشتباهی برای شما ارسال شده باشد، حتی در صورت باز شدن بسته قابل بازگشت یا تعویض است، به شر… |
| F07 | fa | unclear | `refused/none` | refused | n/a | offline-only fix; LLM routing is out of scope for this check | **خارج از محدوده انبار داده تک‌استور** این پرسش به انبار داده فروشگاه تک‌استور مرتبط نیست. من به پر… |
| F08 | en | hybrid_refund | `hybrid/refund_processing_sla` | offline | **yes** | — | Under the TechStore refund policy, approved refunds are issued within 24 hours of the refund reques… |
| F09 | fa | hybrid_refund | `hybrid/refund_processing_sla` | offline | **yes** | — | طبق سیاست بازپرداخت TechStore، بازپرداخت‌های تأییدشده حداکثر تا 24 ساعت پس از ثبت درخواست بازپرداخت… |
| F10 | en | hybrid_refund | `hybrid/refund_processing_sla` | offline | **yes** | — | Under the TechStore refund policy, approved refunds are issued within 24 hours of the refund reques… |
| F11 | fa | hybrid_refund | `hybrid/refund_processing_sla` | offline | **yes** | — | طبق سیاست بازپرداخت TechStore، بازپرداخت‌های تأییدشده حداکثر تا 24 ساعت پس از ثبت درخواست بازپرداخت… |

## Notes

- The offline unclear checks require an `analytics` route, no guarded SQL executed, no default number in the answer, and the localized no-match wording. Fix 1 targets the offline engine, so these questions are scored only in offline mode; in LLM mode they are recorded as informational and excluded from the score.
- The hybrid refund checks require route `hybrid/refund_processing_sla`, the expected period, guarded SQL selecting approved/within-SLA/late counts and shares, a verified answer with both counts/shares, the localized on-time/late wording (`on time`/`late` or `به‌موقع`/`دیرتر`), and the cited refund policy chunk.
- This set was not used for tuning: the fixes were implemented before the fresh run and parameters/thresholds/prompts were not changed on its results.
