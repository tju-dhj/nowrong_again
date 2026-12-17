"""Combine manually selected, same-student/subject records without sending data."""
from collections import Counter, defaultdict


def combine(records, redo_only):
    """Build a temporary print record. Source records and cached reports stay untouched."""
    if not 2 <= len(records) <= 8:
        raise ValueError('请勾选 2 至 8 份已完成的诊断。')
    if len({r['id'] for r in records}) != len(records) or any(r['state'] != 'ready' for r in records):
        raise ValueError('请选择不同的已完成试卷。')
    if len({(r['student'],r['subject']) for r in records}) != 1 or records[0]['student'] in ('','未署名'):
        raise ValueError('请先确认每份试卷都填写了相同的学生代号与学科。')
    records=sorted(records,key=lambda r:(r['date'],r['created']))
    recent=records[-1]
    headings, qs, warnings, strengths, suggestions = [], [], [], [], []
    topic_papers=defaultdict(set)
    for n,r in enumerate(records,1):
        ref='卷'+str(n)
        group=[dict(q,paper_ref=ref) for q in r['questions'] if q['status']=='redo' or
               (not redo_only and q['status'] in ('review','doubt'))]
        headings.append(f"{ref}  ·  {r['date']}  {r['title']}　选入 {len(group)} 题")
        qs.extend(group)
        for item in group:
            if item['status']=='redo':
                topic_papers[item['topic']].add(n)
        if r['strengths']: strengths.append(f"{ref}　{r['strengths'][0]}")
        if r['warnings']: warnings.extend(f"{ref}　{w}" for w in r['warnings'])
        if group and r['suggestions']: suggestions.append(f"{ref}　{r['suggestions'][0]}")
    if not qs: raise ValueError('所选试卷没有符合条件的题目，请调整选择。')
    if len(qs)>100:
        raise ValueError('单次合并最多 100 组题，请分批选择。')
    n_topics = Counter(q['topic'] for q in qs if q['status']=='redo')
    repeat = sorted((t for t,v in topic_papers.items() if len(v)>1),
                    key=lambda t:(-len(topic_papers[t]),-n_topics[t],t))
    scope='只收录重做题' if redo_only else '包含重做、复核和题面存疑的题目'
    intro=f"依据 {records[0]['date']} 至 {recent['date']} 的 {len(records)} 份{recent['subject']}档案汇总，本次{scope}。"
    if repeat:
        intro+='\n多份试卷中都需要重做的知识点如下。'
        for topic in repeat[:6]:
            tags='、'.join('卷'+str(x) for x in sorted(topic_papers[topic]))
            intro+=f"\n{topic}　{n_topics[topic]} 题，见{tags}。"
        intro+='\n先从不同试卷中各挑一道同类题，比较两次出错的步骤，再做变式。'
    elif n_topics:
        intro+='\n暂未发现多份试卷中同名的重做知识点。建议先核对各题第一次出错的步骤。'
    else:
        intro+='\n所选记录没有标为重做的题。请对照原卷核实其余项目，再安排练习。'
    intro+='\n统计按知识点名称精确匹配，题量和难度随卷而变。仅凭入选题数量无法判断成绩升降。'
    grades={r['grade'] for r in records}
    return dict(student=recent['student'],subject=recent['subject'],grade=recent['grade'] if len(grades)==1 else '跨学段复习',
                date=recent['date'],title=f"{recent['subject']}阶段复习 · {len(records)} 份试卷",
                summary=intro,sources=headings,warnings=warnings,strengths=strengths,suggestions=suggestions,
                questions=qs)
