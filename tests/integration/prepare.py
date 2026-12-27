# Check PostgreSQL parameter inference independently from the simple-query transport.
from pathlib import Path
import re
def check():
 out=[]
 for path in sorted(Path("internal").rglob("*.go")):
  if path.name.endswith("_test.go"):continue
  for stmt in re.findall(r'(?:Exec|QueryRow|Query|One|Get)\(ctx, (?:t, )?(`[^`]+`|"[^"\n]+")\s*[,)]',path.read_text()):
   sql=stmt[1:-1]
   if "$" not in sql or not re.match("(select|insert|update|delete|with) ",sql,re.I):continue
   out.append(f"PREPARE probe{len(out)} AS {sql};")
 return "\n".join(out)+"\n"
