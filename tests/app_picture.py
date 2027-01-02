"""One red pixel placed at column 5, row 3. A key switches to text fallback."""
import os
import tty

tty.setraw(0)
print("Ready\033[3;5H\033_Ga=T,f=24,s=1,v=1,c=5,r=1,i=7,C=1,q=2;/wAA\033\\\033[1;1H", end="", flush=True)
os.read(0, 1)
print("\033_Ga=d,d=I,i=7,q=2\033\\\033[3;5H━━━━━\033[1;1H", end="", flush=True)
os.read(0, 1)
