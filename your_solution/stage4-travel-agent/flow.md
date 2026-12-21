# תרשים זרימה

מציג את הזרימה כפי שהיא ממומשת בפועל ב-`stage4_travel_agent.py` (ראו גם `travel-agent.md`).

```mermaid
flowchart TD
    S[תרחיש] --> TA1[סוכן הנסיעות: פותח סבב]
    TA1 --> IT[סוכן מסלול: מציע הצעה]
    IT --> CHK{יעד תקין?<br/>destinations_allowed / abroad_only}
    CHK -->|לא - בדיקה דטרמיניסטית, בלי LLM| TA1
    CHK -->|כן| BU[סוכן תקציב: בודק עלות אמיתית]
    CHK -->|כן| AC[סוכן נגישות: בודק מדרגות/תזונה/דרכון]
    BU --> TA2{שני הסוכנים אישרו?}
    AC --> TA2
    TA2 -->|לא, וסבב < 3| REV[סוכן הנסיעות: מרכיב משוב עובדתי<br/>ומחזיר לסוכן המסלול]
    REV --> IT
    TA2 -->|כן| OK[trip_plan feasible]
    TA2 -->|לא, וסבב = 3| ESC[trip_plan infeasible<br/>+ violated_constraints<br/>+ question_for_human<br/>+ 2-3 alternatives]
```

כל חץ בתרשים הזה מתועד כאירוע נפרד ב-`trace_<תרחיש>.json` (עם `step`, `agent`, `action`, `summary`, `round`).
