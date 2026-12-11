"""Optional authoring tool (openpyxl). The completed workbook is bundled for testers."""
import argparse
import json
from pathlib import Path
import subprocess


def write(output,catalog):
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    root=Path(__file__).resolve().parent
    people=json.loads((root/'fixtures/accounts.json').read_text(encoding='utf-8'))['accounts']
    cases=json.loads((root/'fixtures/scenarios.json').read_text(encoding='utf-8'))
    wb=Workbook();wb.remove(wb.active)
    def sheet(name,title,description,header,rows,widths):
        ws=wb.create_sheet(name)
        last=get_column_letter(len(header))
        ws.merge_cells(f'A1:{last}1');ws['A1']=title
        ws['A1'].font=Font(name='微软雅黑',size=17,bold=True,color='82273A')
        ws.merge_cells(f'A2:{last}2');ws['A2']=description
        ws['A2'].font=Font(name='微软雅黑',size=10,color='55505B')
        ws['A2'].alignment=Alignment(wrap_text=True,vertical='center')
        ws.row_dimensions[1].height=32;ws.row_dimensions[2].height=38
        for j,key in enumerate(header,1):
            c=ws.cell(4,j,key);c.font=Font(name='微软雅黑',bold=True,color='FFFFFF');c.fill=PatternFill('solid',fgColor='85293E')
            c.alignment=Alignment(wrap_text=True,vertical='center')
        ws.row_dimensions[4].height=32
        for i,row in enumerate(rows,5):
            if len(row)!=len(header):raise ValueError(name)
            for j,v in enumerate(row,1):
                c=ws.cell(i,j,v);c.font=Font(name='微软雅黑',size=10,color=('1F6B51' if v in ('是','允许','可登录') else '29242A'),bold=j==1)
                c.alignment=Alignment(vertical='center',wrap_text=True)
                c.fill=PatternFill('solid',fgColor='F5F1ED' if i%2==0 else 'FFFFFF')
                c.border=Border(bottom=Side(style='hair',color='D8D0CE'))
            ws.row_dimensions[i].height=36
        for j,width in enumerate(widths,1):ws.column_dimensions[get_column_letter(j)].width=width
        ws.auto_filter.ref=f'A4:{last}{ws.max_row}';ws.freeze_panes='B5';ws.sheet_view.showGridLines=False
        ws.sheet_properties.pageSetUpPr.fitToPage=True;ws.page_setup.orientation='landscape';ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=0
        ws.print_title_rows='1:4'
        return ws
    yes=lambda v:'是' if v else '否'
    roles=('approve','device','admin','roster','ledger')
    rows=[]
    effective=[]
    for p in people:
        flags=set(p['roles']);active=p.get('active',True);pw=p.get('passwordEnabled',True);login=active and pw
        rows.append([p['id'],p['name'],p['dept'],yes(active),yes(pw),'可登录' if login else '不可登录',*[yes(r in flags) for r in roles],p['purpose']])
        effective.append([p['id'],yes(login),yes(login and 'approve' in flags),yes(login and 'device' in flags),
                          yes(login and bool({'admin','roster'}&flags)),yes(login and bool({'admin','ledger'}&flags)),yes(login and 'admin' in flags),
                          yes(login and 'admin' in flags),yes(login and 'admin' in flags),
                          '仅自己发起的记录；代填只给发起进度摘要' if login else '登录应拒绝'])
    sheet('测试人员','15 个虚构身份与资格配置','用姓名小写全拼登录。15 个账号统一设密，其中 14 个启用、1 个停用。自动测试每轮生成口令，人工走查使用指定私有文件。未设密场景另用隔离测试中新建的账号。表中不存口令或会话。',
          ['登录账号','姓名','部门','启用','设有口令','登录','审批资格','实物经办','后台管理','名单维护','台账授权','场景用途'],rows,[20,12,20,9,13,14,14,14,14,14,14,66])
    sheet('有效权限','入口和授权矩阵','这里列的是实际入口权限，和前一页的单项授权位分开。审批仅单上指定本人，实际确认仅本单当前指派；管理换人不等于实物交接。',
          ['账号','发起申请','审批本人名下','指派实物办理','维护普通名单','查询同意台账','导出九列Excel','代填整单管理','配置岗位权限','我的申请范围'],effective,[20,16,18,20,19,20,20,21,20,52])
    manual=[]
    names={p['id']:p['name'] for p in people}
    status={'auto':'标准自动办结','manual':'批准待归还','pending':'待审批','returned':'已最终归还','rejected':'已驳回','withdrawn':'已撤回删除'}
    action_labels={'approve':'同意','reject':'驳回','return':'归还确认','reassign':'换经办','withdraw':'撤回删除'}
    for entry in cases['scenarios']:
        v={**cases['defaults'],**entry}
        actions=' → '.join(f'{names[step[0]]}{action_labels[step[1]]}'+(f'给{names[step[2]["handler"]]}' if len(step)>2 and 'handler' in step[2] else '') for step in v['steps'])
        manual.append([v['tag'],v['by'],'、'.join(names[uid] for uid in v.get('users',[v['by']])),names[v['approver']],names[v['handler']],v['start'],v['end'],v['take'],v['back'],v['floor'],v['door'],v['reason'],actions or '等待审批',status[v['expected']],yes(v['expected'] in ('manual','auto','returned')),yes(v['expected'] in ('auto','returned'))])
    sheet('人工样本','17 个场景与单据预期','人工库经真实领域动作生成。撤回 1 笔后留存 16 笔，11 笔进入已同意台账。柜门按文字保留前导零。每个自动用例从独立空单据库开始。',
          ['样本','发起账号','表内申请人姓名','审批人姓名','初始经办姓名','开柜起日','开柜止日','取时','还时','楼层','柜号','原因','准备步骤','预期状态','进入Excel','可生成纸单'],manual,[10,19,25,16,16,16,16,10,10,10,12,17,46,18,14,17])
    views=[[key,len(items),'、'.join(items)] for key,items in cases['expectedLists'].items()]
    sheet('人工视图金标','初始数据库的可见样本与排序','从人工场景库重置后的初态核对，sample tag 与实际申请号对应关系在创建数据库时生成的“样本索引.json”中。',
          ['账号 / 入口','预期数量','预期样本（按显示次序）'],views,[31,18,104])
    e2e=[[c['id'],c['phase'],c['title'],'、'.join(c['refs']),None,None,None] for c in catalog]
    ws=sheet('浏览器用例','36 项 Playwright 门户用例','此页为测试人员记录模板。实际执行状态和真正的 PNG 以对应运行目录中的 index.html / results.json 为准。',
          ['编号','执行阶段','浏览器测试目标','需求 / 裁决','人工记录状态','证据位置','缺陷或备注'],e2e,[10,23,53,28,18,42,44])
    validation=DataValidation(type='list',formula1='"通过,失败,阻断,未执行"',allow_blank=True)
    ws.add_data_validation(validation);validation.add(f'E5:E{ws.max_row}')
    wb.save(output)
    with_check=load_workbook(output,read_only=True)
    try:
        assert [s.max_row-4 for s in with_check.worksheets]==[15,15,17,9,36]
        assert with_check['人工样本']['K5'].value=='018'
        assert all(v[4] is None for v in with_check['浏览器用例'].iter_rows(min_row=5,values_only=True))
    finally:with_check.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('output',type=Path);parser.add_argument('--catalog',type=Path);args=parser.parse_args()
    listing=json.loads(args.catalog.read_text(encoding='utf-8')) if args.catalog else json.loads(subprocess.check_output(
        ['node',str(Path(__file__).with_name('run.mjs')),'--list-json']).decode('utf-8'))
    write(args.output,listing)
