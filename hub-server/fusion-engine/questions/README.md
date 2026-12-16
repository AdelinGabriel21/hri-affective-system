# Interview questions

One JSON file per interview type. The file name is the `interview_type` the app sends
(`software_junior.json` → `"software_junior"`).

| Key | Meaning |
| :--- | :--- |
| `title` | Name of the interview, for people reading the file |
| `intro` | What the robot says when the baseline is over, before the first question |
| `questions` | List of questions, asked in this order; any number from 1 up |
| `closing` | What the robot says after the last answer |

The robot speaks every text exactly as written, so write it the way it should sound: full sentences, no
abbreviations, no markup. Use straight double quotes only around the texts; inside a text, write `\"`.

Check a file after editing it (no broker or robot needed):

```bash
python interview.py software_junior
```

The hub reads the file at every session start, so a change needs no restart. If the file is broken, the session
does not start and the hub's log says why.
