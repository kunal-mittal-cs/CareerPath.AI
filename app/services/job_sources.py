
"""No-key public job feeds. Each result links to the original publisher."""
import re, httpx, html
from urllib.parse import quote

TIMEOUT=9
HEADERS={"User-Agent":"CareerPathAI/1.0 (career discovery; source attribution preserved)"}

def _clean(s):
    return re.sub(r"<[^>]+>"," ",html.unescape(str(s or ""))).strip()

def _normal(title,company,location,url,description,source,salary="",tags=None):
    return {"title":_clean(title)[:180],"company":_clean(company)[:120] or "Company not listed",
      "location":_clean(location)[:180],"url":url or "","description":_clean(description)[:1800],
      "salary":_clean(salary) if salary else "","salary_max":"","contract_time":"","source":source,
      "tags":tags or []}

def fetch_public_jobs(query="", location=""):
    q=(query or "").casefold().strip()
    loc=(location or "").casefold().strip()
    found=[]
    def relevant(item):
        hay=(item["title"]+" "+item["company"]+" "+item["location"]+" "+item["description"]+" "+" ".join(item["tags"])).casefold()
        terms=[x for x in re.findall(r"[a-z0-9+#.]+",q) if len(x)>2]
        if terms and not any(t in hay for t in terms): return False
        if loc and loc not in ("india","remote","anywhere") and loc not in hay:
            # Keep global remote opportunities, but avoid irrelevant fixed-location roles.
            if "remote" not in hay:return False
        return True
    with httpx.Client(timeout=TIMEOUT,headers=HEADERS,follow_redirects=True) as c:
        # RemoteOK: public JSON feed, no credential required.
        try:
            data=c.get("https://remoteok.com/api").json()
            for x in data[1:] if isinstance(data,list) else []:
                if not isinstance(x,dict):continue
                item=_normal(x.get("position"),x.get("company"),x.get("location") or "Remote",
                    x.get("url"),x.get("description"),"Remote OK",x.get("salary"),
                    x.get("tags") or [])
                if item["title"] and item["url"] and relevant(item):found.append(item)
        except Exception: pass
        # Arbeitnow feed (primarily Europe; useful for remote/global discovery).
        try:
            data=c.get("https://www.arbeitnow.com/api/job-board-api").json()
            for x in data.get("data",[]):
                item=_normal(x.get("title"),x.get("company_name"),x.get("location"),
                    x.get("url"),x.get("description"),"Arbeitnow","",x.get("tags") or [])
                if item["title"] and item["url"] and relevant(item):found.append(item)
        except Exception: pass
        # Jobicy feed.
        try:
            params={"count":50}
            if q:params["tag"]=q.split()[0]
            if loc:params["geo"]=loc
            data=c.get("https://jobicy.com/api/v2/remote-jobs",params=params).json()
            for x in data.get("jobs",[]):
                item=_normal(x.get("jobTitle"),x.get("companyName"),x.get("jobGeo") or "Remote",
                    x.get("url"),x.get("jobDescription"),"Jobicy",x.get("salary") or x.get("salaryMin"),
                    x.get("jobIndustry") or [])
                if item["title"] and item["url"] and relevant(item):found.append(item)
        except Exception: pass
        # Remotive remote feed.
        try:
            data=c.get("https://remotive.com/api/remote-jobs",params={"search":q,"limit":50}).json()
            for x in data.get("jobs",[]):
                item=_normal(x.get("title"),x.get("company_name"),x.get("candidate_required_location") or "Remote",
                    x.get("url"),x.get("description"),"Remotive",x.get("salary"),x.get("tags") or [])
                if item["title"] and item["url"] and relevant(item):found.append(item)
        except Exception: pass
    dedup={x["url"]:x for x in found if x.get("url")}
    return list(dedup.values())[:100]
