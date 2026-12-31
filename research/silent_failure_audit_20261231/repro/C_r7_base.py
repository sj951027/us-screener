import sys; sys.dont_write_bytecode=True; sys.path.insert(0,__import__("pathlib").Path(__file__).resolve().parents[3].as_posix())
from us_calendar import baseline
import inspect; print(inspect.getsource(baseline)[:700])
ds=[f"D{i:02d}" for i in range(50)]; cnt={d:6530 for d in ds}; cnt["D20"]=6530+5887   # 하루만 ETF 가 섞임(20261229 목록의 ETF 5,887)
bad=[d for d in ds[21:] if cnt[d]/baseline(cnt,d)<0.9]; print("머리글이 하루 뒤 복구돼도 완전성 90% 미만으로 막히는 날:",len(bad),bad[0],bad[-1],round(6530/baseline(cnt,"D21"),2))
