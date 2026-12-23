"""One supplied observation; no API, persistence or combined attribution."""
import argparse,decimal,json
def metrics(impressions=None,clicks=None,orders=None,revenue=None,cost=None):
    d=decimal.Decimal
    def ratio(x,y):
        return None if x is None or y is None or not d(str(y)) else str(round(d(str(x))/d(str(y)),6))
    for x in (impressions,clicks,orders,revenue,cost):
        if x is not None and (not d(str(x)).is_finite() or d(str(x))<0):raise ValueError('指标需为非负有限数')
    return {'impressions':impressions,'clicks':clicks,'attributed_orders':orders,'gross_revenue':revenue,'cost':cost,
            'product_ctr_fraction':ratio(clicks,impressions),'gross_revenue_per_cost':ratio(revenue,cost)}
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for k in ('impressions','clicks','orders'):p.add_argument('--'+k,type=int)
    for k in ('revenue','cost'):p.add_argument('--'+k)
    for k in ('source','window','video','script','product'):p.add_argument('--'+k,required=True)
    a=vars(p.parse_args());data={k:a.pop(k) for k in ('source','window','video','script','product')}
    try:print(json.dumps(dict(data,**metrics(**a)),ensure_ascii=False))
    except (ValueError,decimal.DecimalException):p.error('请检查输入口径和数字')
