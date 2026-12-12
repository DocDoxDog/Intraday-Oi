-- Pin the function search_path so caller-controlled schemas cannot shadow
-- unqualified objects. The function body uses schema-qualified table names.
ALTER FUNCTION public.claim_market_news_stage(text, text)
  SET search_path = '';
