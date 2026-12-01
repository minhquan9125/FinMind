export function restoreDrawerFocus(element){
 if(element?.isConnected && typeof element.focus==='function')element.focus({preventScroll:true});
}
