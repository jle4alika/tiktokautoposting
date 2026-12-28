import pytest
from tiktok_auto.studio_inventory import InventoryError,assemble_pages


def item(ident,post='1798440000',scheduled='1798440000',status=140):
    return {'item_id':str(ident),'post_time':post,'schedule_time':scheduled,'status':status,'desc':'x'}


def page(items,cursor,more):
    return {'status_code':0,'item_list':items,'cursor':cursor,'has_more':more}


def test_assemble_complete_chain_and_deduplicate_repeated_scheduled_item():
    pages={0:page([item(1),item(2)],2,True),2:page([item(1),item(3,status=102)],3,False)}
    assert {x['item_id'] for x in assemble_pages(pages)}=={'1','2','3'}
    assert assemble_pages({0:pages[0]}) is None


def test_assemble_fails_closed_on_invalid_page_or_time():
    with pytest.raises(InventoryError):assemble_pages({0:page([item(1,post='bad')],1,False)})
    with pytest.raises(InventoryError):assemble_pages({0:page([item(1)],0,True)})
    with pytest.raises(InventoryError):assemble_pages({0:{'status_code':0,'item_list':[],'has_more':'false'}})
    with pytest.raises(InventoryError):assemble_pages({0:page([item(1)],1,True),1:page([item(1,post='0')],2,False)})
