"""CryptoFiner artwork. Rebuild with tools/build_icons.py."""
import base64
import zlib

NAMES = """
arrow_down check box_filled box_empty custom_equalizer contrast
stacks add upload bucket arrow_left_right dragable
more close subtract radio_filled radio_empty box_intermediate
checkbox-blank-circle-fill info error render download update
pause dropper
""".split()
INDEX = {name: i for i, name in enumerate(NAMES)}
_NATIVE = dict(CHECKMARK="check", INFO="info", ERROR="error", FILE_REFRESH="update", ADD="add")
_previews = None


def value(key):
    if _previews is None or key in ("NONE", "BLANK1"):
        return 0
    return _previews[_NATIVE[key]].icon_id


def pixels():
    return zlib.decompress(base64.b85decode(DATA))


def register():
    global _previews
    import bpy.utils.previews
    if bpy.app.background or _previews is not None:
        return
    import numpy as np
    masks = np.frombuffer(pixels(), np.uint8).reshape(-1, 32, 3, 32, 3).mean(axis=(2, 4))
    _previews = bpy.utils.previews.new()
    for name in sorted(set(_NATIVE.values())):
        icon = _previews.new(name)
        rgba = np.repeat((masks[INDEX[name]] / 255.).astype(np.float32), 4)
        icon.icon_size = (32, 32)
        icon.icon_pixels_float = rgba
        icon.image_size = (32, 32)
        icon.image_pixels_float = rgba


def unregister():
    global _previews
    if _previews is not None:
        import bpy.utils.previews
        bpy.utils.previews.remove(_previews)
        _previews = None


# Generated atlas
DATA = (
    b'c-rk<%Z=kovXu$+;L?H%8t?$ogVt`Aq6d-(;%=6b2cid}2c!j0+|23%LwP{11{mO>^`z=5@uU1iWJXr0`ku3BpsQFX$oxb`Mnpy~'
    b'761SM000000DMQpSzZ)*7KdR^>+3t}RGvM0u)j%&gz1yZb%IMGOW$8-=#!xIq5@R(f&$d^VgknW$Ia#_EMP?6y^Z^{lN2zfe`iYs'
    b'1t{nx1t{s|1Ze1`1Ze4H1Q_Tg1Q_Z41z6~P1z73*1Q6(b1d!<61rX_71;kYPsQ~htT#)G}0tzaBPp2OXxKQ~!2K`7tOXV*)^n-ws'
    b'+`k=%{zE`Vw;SVA*PR$<Cii&&0000000000000000002^1jKoLxi<AS3c?-@;gUlD327fL?cs)O7Szwe(hCbn6ln>90%B$6Ln_AK'
    b'T!SWV93GTyx>yf^x{J&(O&^5kJ7Ii&{J#;ISC5pR_sCXs=7$;$C?9Me?HzT3gJ|{O+783Ddy?tgI**}wQVR9$<45as6Qb>q;w98N'
    b'tLZO>^q+&s#68a2?JUv9k7T#@shQ)>e;#j5x+eAR<DqqwZJa*@l;W-PhSNhpF5Wt`K3<8p&U79-^l?4WnzrfDaQiqXshERnAIHSL'
    b's}$;wf`>76w&=gsZ9OI{;87pP4*d3!ojLV!L28{@A2XKAgpqsVq)OwPh9~BdL~_fe&3x>`><uzmljs>oQIp81O0ysWB$i8}m3j%&'
    b'$5JK{p^p!t`*;;*nz^Y`7i%)iEEpEmK9Gyz!zAhg@qa9rf!gP>ZbYH@7xC%Z9peQ60000000000@QO&cd0E%B`uzCq7iFHM&Rg28'
    b'hWANM=CCV`i~dSRpR>L64E8q(EH8S}T-j*od+V&fI-sXIm$IuPvas|t0Uq=e|69`g@Z0@w&D9GwH+O#Zgn1rBy)VBx5OBD9BM<ue'
    b'<`39j1z?y2wFG~y=f8?Tzgp@4rrj-<%Y94YPub1iZQh^QbUq!Rn_Q!4UebAt(9%jz5>PUS&r~Ve1=KwLxkj-H;PD@yRe0yfuX<RO'
    b'M36d80CV4F<TZ}LzZwnRf+~Q{KMdv7H2AR<;Xlom<&l7+0RNCa6E#m$^XSb#>f2JGTTZ_GnX0viACAI~PW%V;cu(yDNc=;F#WV|a'
    b'6sC?^cm7eNtkI@_YBU9fe;6r+!9q|ApzueAsoGcsQ1~ANN-HxmY6=SfyW)v1HWi$?@xQ;K&LT4EI@0*8Z>D^#H@Hlyh&X?HqcwWa'
    b'3y?A2GOYk1^H8gbq|DEiMpH=fk2FO_;ji5V#P0SLX+Ii;;eTj~6@|aNx(b+V+)B~SZ@-G8>_W27y<883{Y5InpMKT;F8Ka5^!_>$'
    b'pf{%I6k+`vqijFt*N?x_zckKyb%Hf-H|YYl&L{XMgZo#5`-g7=ocf@nCr>60qv%Zc&)=|PenPk7#z&4Fhdo}f5p60Od$o4XI$Umc'
    b')eRcnsygj9OGNPi000000O<I>`9Dz}H2)_Hn*S4p&HqV||3ht@>b8McE|sGry8Ys|{qV^D={AI67mafY?D;>VIkh7W>S#yL|H;%@'
    b'19YbdHUH<#nvp~85@P-j_n_P0_{vGI&pr#Au=0O$zCz3y`9Chl03V0F4gOWGBS-!53!8u2?G$4~&i|?17QC98|C77%TmQWDY5w8!'
    b't@%HWCP7M#AAMJTdw_#BKm+kFzz=@#gCG3h2mhz@Ti18kS2X@m_HAhUJoNq|eM<h6-5-VC-#xz2rP|kHZ(e`h{(2~g=I$RbZf^6d'
    b'V+#$Qi=4E{XVx_w9GaF4m#r!}lH*ik<o{5ezERG||B1%lI*Q{u8oQDS`9G6{>b}miG}TPV+b^=b{u}21B*F84Dn30g|7RUK|0mi9'
    b'&;MC}O8(CY`9A;v00000z;A%0?E5m7drs{ON~NBg<9$=xOFgG^Wu-FDX&ouK%yXa3Unq|Gs&F7aH%EP?`6{W;IsRSr?~mvH&D%p>'
    b'C<#x0{`GU%P5%7XpA3G&X~t;2ZT(qE^8fLl=N<8X{-EyNt^EJ^soHY?{0DRT>L%tNKh=BspMS{k|3~MH_>Ty`!Sg}t<jm}{`_tr3'
    b'`IDo5)QaUV6aT-w`J<mE{-2RA|3A(CrhhWjr;`6)X8!+Ws5hm8vv}q@U;h7^`Ty(7?|#7hbNFp~{r~*hr?O3Xum1hhuGf9WCq=J&'
    b'%&$Kwdfi<=M0&j*QT5wjoUT=O^8YyMXOmw4`KSN-LjLYQXzl2(*R|uow0d#Ior`_Knm5XMXkL4n^S<Jm4qUzUKjZQ6^DnF6z}LGq'
    b'sqDsQ@$=U`9zS2N^Z5CCy&%^0aMkNMi=VI8dHj64mC4W6>lrWf&erSJeGYwnTuAV9_ib!`re3%2V_obk-ag;D@4r^jLXiKi*MCy='
    b'`k9>A;^ub=?Ei7*5A7fO?*7Bj{?(7QvXgr5v;EtP<kWSiMD95N00000004L)Bw1e9Z&CA0UFVsoK^t$&r;0Rvxs7GmGi_PuGV>;n'
    b'@{7qQbjkfL)ZSVv_3#P{&GtT|GDA)3NKd|O>EJYI7&Vd_{!n_Vk#yc~mTxria<iY;f9<*RVRi=Q^kX(oq8}%>vo8wzPF)Bnn%0=j'
    b'9O*lKnW3o!x`6Q!r<1Yk;&Cfc`(S(@$j0{YhEsg$7aCTLq|srehB>WhM~a5pNTi82xMXJ~m~L9SzJFR%Zl|9$x_u#Kw9e$L+f0vM'
    b'4&z@A#h2_Yl&gk=su<iMQVlqpHXY7Mj-Figwt8t>>bcCv>z`Dgq}Q7#qMxsSZhS+{_%eFxf(uPC<T_0^6Y%_zMm14BAA+rEOUvV2'
    b'W@(x#idM9&VymYQFigs=;sADRS>Hb%jR-@uRDGkR8v4Qb$Li5Djb+70qkxb0__)HOx9k1+Br!@j%o`}NjZQ_ZBi2XW9wYutt>2|o'
    b'v#VAoAeoIc?G!d2@Q-vCer;!?ueR~0_O(zoiLLb+F18t>KDgV=W{Oq?*+XUK`?3V;d&K9k{K^|RB>5Fhbf*4&YuA7a#f@O~tbbeA'
    b'@j2JBGk&r9At%TAMXet)yO%De>W7SKC5>-W8k)PYeSSi&A2QaaIaxnH5@@Ws5~D@)VG6A5>63&d?#U?18GpPbH&Fca`jquOrblxN'
    b'7yIP#jrQ^(?|LYIGK@>6eQ132$g~e1BZ#n9i+88>^PaFJ+UNEmq-<E*hY#gLSbm)?xvp)_-Y&EDN281q>UMd&Atz*^4Es}R37Szg'
    b'ZHg=Fz;qjp98ok!)|urt8abkfIXYt#VM`u4q~bI4F1XDDvwx;^@Xt*5jE36m(`~)014}1i<}~ndz};GDHTUnWN+188!c1!pS^CRA'
    b'nP!K%Z?xn4>tn_pSG?LbAJ|jr_pbhJ(kGl<{o4!5HC^3i;e*I5q22k#7w%YVFNz+mkACr;&FSeYy3<A|zVkjG*1M{Dvzyzh+O3gr'
    b'1poj5008g}5T|d515ihkJyCO5MUw2Q6eEG;qIb)-&?Eu%g};>>Z_W8jeo0vR)GL8@(zc64J6YPrvz>J9a=u??eD-W7O}kXPM=K<|'
    b'%C(&|?b6OSbMdBiXs1}2i_jgF@0F-;urBlx;-0z5Rc?*-zVXuDF3(%z){qo2Lr-cKYddKJ@SW@Cf7(v1y?t8l=6~Eyh4!J2(=NJp'
    b'GPptSm!|tTMQ-iX9YZW{SbwqpV*SPXi}e@lFV^2+>u-|gc^WFTkQDDz`%=h@nCXp+)ZrSezgU0e)?bl!BDag+`YY5<NqO}~ssD(i'
    b'zY0K~v{GJ0pk05jLij5F(Cy=P@6nZ>E0Uc2>CLrJG<GW$6uU-aw-OqLY}c$E+KFe^Fx#nhNVXuilcT*yY$v}Y6iYj`0!b*^c5-hQ'
    b'N;^p<=P28$l}*lhZ>M(=?J<}Mz1;1VNc{l-00000002N@e{sKSE!_UXxfU%Ej(4pwUq9FfxYja$75>5+K=XrZE$mm}@2{j9GtO|T'
    b'rT#kniOWe!m+2d50*B_$+z(Uo)I%Tz@!k1rLWDwyzy3b_Nt$MPo|kn!3cmGqUEY3}rOwF&X`UAoN<+M^u8TZpO}W$|P}rv~nv4T-'
    b'Tb06bHSI#hY#}PYYkcZe+9!1XE>edU>R2;ix!WD9iX^71s^f0Abkz^b<$AZ<RTE)1%IfyR^-?mJ@jdnD=dCYT-@n$r`tJ5;X#4!T'
    b'?_Y*xt;PQLEBpiB-G36=zvO(^)T{XSaMu(70000000000@Ktz^f7SK-?Qw7M{rms?;$JIn{A<Nw&s^ePbP1_je1z;br~}7$u7TrU'
    b'jz_@AZpFflpL|VSbatUX(@Ua6M|Kmn`v}Si0DKUamy5aJy&rwgyElQ0GGO%djy`Dm9`XJn@Pi-x;0OQj!XIUa`e{p3*N05TqSbHq'
    b'`b^^Odx0I1>t-?)cz+YWL=PBtV};1@(Pr^=G6N{_PiVA^P&IufHp8;8^hyDlsE)|O(mx5v#FghZEd63}9O!pJ)PEK<J#Y{ZivHIf'
    b'z3pld5X<EP0000000000;2R+>wN;QM;$yKf{lY&!Rtn`o=wQhnx%l#TLU|Bh)jqND13G~Lbka&_Pw{Kcsc`8TQT9Gv>urE<pWYdA'
    b'k@lW!pGKc#Lq#R0zB!-1@yrx6BhhK$Oom>s$Fi{W5&|s6?z6D;z5)oP`m?a~J_3jr4U7dOt3;Z9Bp|s@#5xkD9|SavbHNek28mw+'
    b'R*Z0-TIZMre4O0f`WpvI0Xh9(aL&$~%sBk9Lt<ve;CD(b&B*+bTjpv*<<I=?cF3g%510QEnEx7<KjLOk%rcG1@4s*pAkRM)K;}=~'
    b'1X%fNhs1-CfSjz|QjUO*%%3<Ju?f9!!z1tf!Z5=bf#KDlvm!P<CE?=47O-M%tVh`<Gyx-PgES}-o`4bkf&0A#0VDb|zrU;k#`Mub'
    b'T)>FF<4hQ$09SgV0C#$l03UjS06%)GfXtKLA|Si^(oY2>^7Ipy>3SeTKNYZ28o`~PGbK|P2T?6XKNZm2^>4K81?lG&^<}cPY$ZHR'
    b'nZ$uI6LiHE&r*)KM0uF)DCg&ks%LuH6u8~o%bYG`5g*4M@?8LDar}NMb$42ab4ABEga`lt00000056Fs4Qj049W;l4NiT0Z?Mtv?'
    b'xLM${PDS9uRCU;5?u#aHwfNAd<pQ7fTZBGND3Z%z$n%s)7Ku4!wj7eCSkdMSpPyGHEM@a|f%#eO<B(MvcVYW?5ue(S<1_gDdKLYU'
    b'eLwwt4!pjEULQlR@1gCJUvcg(++_pVO+e6^b<q;e=ua^8qe7^ViW<Md$bG0U$UbM5(rZh)(TBORCJTGx*CetjPd`0bAWlC^WDVLl'
    b'^8DmPP`C45D^A&12LY@+Q2u!)UIE`rV15V7ybaqvtp0U6??oP;uIIf1&#%Se5SV|l3Ctf_KL=l5g0GLk*Z1&d{(HJ<7tm3AywQiV'
    b'4`Jv7000000002+T@W9d>$N$=)StV0Ar7>kGcn2nX(&H;ef!y)9-OXidT#rvizc@H-0Ss6FM4picgoQEla|)~oQtc*M|KtRorUI~'
    b'UDI{8{ruJXH}v=nJ-;R`eWv`Jjr|ABp7wKoAM9`Mdfvy>p925@`v>+9>>t=auzz6x0002{2lfx_AJ{*ze_;Or000000000000000'
    b'008{1;Ksa|u`q7Tix~^!#=MxZFs@IY>8t0)6u7YlZcKz5E8)hxxUn#9Oo|(;3eC@rd2wT5q5C)V_zXS2_%SbbEQ}lTV#mU`F)zfz'
    b'000000000000000000000QiNhZtB$j*y{F}%iTf0E<Y-4j}^4Xp5Oi>plGZ;95t@>n;-YnG=?i!l8bYF>me@MYXzje`x(O8em~H-'
    b'zBv2+CnfZA)f2hj<yqqk*;V7Cm|SMhAD_`A@;V<zQR96=F`8Tg(8S~4#S{A0t$ubgx&CWBjFQRCY0j4jO|MDlA6j75dtQvD8iB(&'
    b'&E)Rpnnl0!r*WwnyKbZOZJZX<pBz24^ejK1D1^?=s;9vmXaCCXNhf?Y1zmv9?O7|yEA<G|K>p^kgNi<1$l>@*e_Sj=3Xr9r&srCY'
    b'ghekaAP?KWfyZay`ITs|5$z@PgXxmh-e12(jY&T@-uih)e>@7+u22vBqiV&JQ*68Y&-QZDAh3NhwXeFtzM8IRiO9eoFNS){kux$U'
    b'mw=roLp?crkJ6b19vQ87-;sIb?>{(wyHh=}_p+fw@9&1z@3ilhb^`m;*0jHFo!>trS+I{`#Gk~cUjxT7w4-0c=;Sa!*VVZqtbnVk'
    b't=8~n0RR910000000000000000Py=DNz*LP^ZJHIJo0k?-|dH4nmVVx<#|!p{gr^eu8TZRS?na@nHai+<mv=+Ta|A7C6&K-<L{~b'
    b'og07mD(w@xf5(Acdh4)ez;d@cRuxH1S5?Q|Zt1EYmdnj<x2tY=1e4qQ|875AFP8~4C;$Ke00000000000001?k!1OM1mjZIc_!+Y'
    b'jJM^JOT90*u?%~rb$6GUH+hs_Oupeu?soukYYjE@TX*)fq4>9()RF!`b<I27ARRY!-+#j&N>8V9&-=~tjV4}h_GjOdy0bHyryuk4'
    b'gFj9_r#L6{-A*|Oqh04JAhWYSOP~uF$B$0Nu8U6&@uTsH=#A~+4ga)s!z%EQa1SXSG-q11pL=Faw3J<3V|3OvWwZ{xxJKO3TPSxq'
    b'mOKnNn>LMl>XTDF{uo0M@%0raGFL@?zvrkvC{A6Th{wr$UE@c^Xjb$^r0aqUO)<=0BcG|$KG%J?QB8a-<=yoCR7D78hq|MV5XFww'
    b'udlAqFw^-t;fk5ZFo@J+Y9?U%6k*_%%5T&zlnvpJm7`~+o^j?9A1iAbM51b*$W*@~QZ-Ow8=aG)M1{$4D8^4(&tm5)HQSR@LJqbm'
    b'Tq|B+Wwv})iqTiw_)}{0Og}ZX@m~}(q&D-{irJ}EL8?2jELLJ;`+M8(ZKmg|^PkQ1XAXZW)4%OkjnB~YD_2eMj-1kE)eo6!P}B9B'
    b'wHBpPKgXu}X*~V>XbZ3PrDLv-`U-Pr?)s=%-#bF<kk)sdebN!C%Ter;$2ZQ*R8<qrb_b7Tx^%J+ce79Ec24%;V+1|z)#BqwLibb_'
    b'<*_GhiT1hTGk+Yb`#pEn@rS-)ZT9&vR^0X%oo&w+cz-lnQ0T?Qh7CEPTx7~F+cer8P+VCDrrT)bh@v^N&MddlX!AiVra9KgTk^<Z'
    b'Y{<v8qe`=XrgX~h%_ciVy?<%4t8{f>=_E|qeH?JNR$9&dd#lo~O52mpZw^`d%RiZBhsM9sXndyoSI_an0edR_e&L3c^a*EI|F&Y;'
    b'Qmn$8g%2XLgm&j&0C#=Tv7dzMcEy|1(^qt-jZl2&eLk#r?-}%MRqfWun+E^@0002+wXcx>quwMU|Htk~LH>`$KY;w7N!ug;hcvB_'
    b'|MQIBIRD24@BANX7hGtHA?NB_ulyg%Aoa-q;e9|%7zPejfqVWB5w7_^R5<4U@EeGi|3imc{tw??(hk1b??xA={2z`v>5~7$(LpZx'
    b'KODH^&wzhGE7QO2SB=lm^DFne^2sg#hYq*=A3^=B&i~=AFWmee!Sylp`X1Uo(dGY8Uf(bON60?Z=l@XmgdX`nl);1iALE7``9CH{'
    b'6!L%O&R69BApgfOPLcmZ0P=qT000000Dy-Dz0J$I)|}zI{i4h>XX`oI)-?0K&RpDSIipH{&rZ|Hn0Em1(sZKc$_69HC2_jIpr?9e'
    b'v#TSru=F$m)5fWGo8@w;_75!YrTZ)GabP=rw;>F>Xwz|0P)2i#x;Kn=S8@tU=HyZsIV;TbU`Vexvu5PrtT2174`e^7)~A+}UZ1`H'
    b'Oei0)mGJ*(_QBJ+DBR8#{u%;^nag^ywT3TKkJldsU{c!~)NTu&HN5B<AGH2?DHGo;Z6D}p5|HDw-<97p{vIJe;hXcv=?$?sf1Kur'
    b'sgYjShx}QP8~;k1;eJ^O@UN)lRUG-v`T5@bvDxB`U!DJvw4;tMyng>KR@yIUS3>h^x!YHhSkk%L@0PK+en@Uxie(J_`S;|vuJ32q'
    b'SD%r;SALa!9(sR~%H;2*U$wt`d|~ghKke<U8+v~|WOupy2aKEB{OZ_3gXbbAZSu*<S96D^CCO;(bfj+NRI~Y6N6R?X=^N!&dJ5LK'
    b'*jrC=Tt{P9G9d+Pa=B_>-!Bo?Ovv<p^>EGfPX_m|2KNu^>fu>4b?8~gNyVq<<w&iWpYT*K&pPb(9fv)3P`GPiD^+XfB&OwNcd9Cl'
    b'oZBx>yN&C`yZ`_I00000000000G|)j{a@a&-2deZ>-}GTFK@s9%Lk<UzdYWabpMw-i1&XvcP;UL7U9;BY9adlIBuZd|K+9>==T%J'
    b'H;;3vqXCTjp=1ZY&=la@&-IG@ocq6Cv42C4&(QOWasStA>NoQJUoX18knjI;7tjT4oj3c0a{rff6P-m(MC<)u-ow;<|Ca<z_kRHZ'
    b'0000000000006uwQ2$2*)c-NG4eI~U=u!XY=~Ynw=e6tq#M%KUQ2!@7^afq*U;n2uj&bk$KdFVlxBkz;64dmq|5ICnvcC0yE?4sf'
    b'KECJ2Z9(xb=Qsa(Vyl$zS^sBLwLf+Fd+_`5Tl?3yzJxU?<i+{htK|+BPkx(z^X0ecXJ7u6ZGrNwPja@TJ^1p!ojLCIQ7C?+eX>CP'
    b'ncsjvNdoe}`3wx1$)5a?+5Ysd|C3vG2fp@CZ^>Hq<hQPmp7npM{J!;nI!o4`Z~Y%z|N7Sd`N;CpY`y*K|GZshqrER&r2dayKcM~('
    b'&GBOVbkzT`K8*T5U+f=7{U6exM*SZE000000N{BGf&3rM9tQb8U$wtO{*MXB|1mv>{2$N!AA^5YApgf0fAP-$i2~>Uc>Cuq0Rmh6'
    b'#WVlMKR)tV@f}SE+2Sw0{NC|3TYS(QfAPQn%N&1s{rId6;1A9pG{3@}|LM<fiNE{u+wwnOJ-;Y)ev~c$^KYL27CJu=`I#@C|LL3m'
    b'^YZ!67Jgg)r|<n=-udmJ^YbnH3tRrD_x)ey{7-@WA7lQfNdAxEd<yb^NS+Jhrz8Kz`Y`f;zSuvE{2$VwM*a@~000000002M9jklZ'
    b'8+Chh&x1=D<Z<DUfJMHOhn4xpzmvx$H;v&mO8Tn@tWKlIi{9#2^JyGP6XjQLm^wKgTBqG<(%uvwy<F~EQVR`tQEa#qaznVY!Xy1^'
    b'oPecQ3REYf5?ibPJh#-pu%M;p|7_j(bI<xeHu%Pmy!kERkti$g_pg;%ko=sH+Sa8&`0!6PlUmDo@Xz(CQVY2AKkHT17r681Bt7ZO'
    b'uUd5!E#%Cf(Y)o({H2P&l;c;fnvER4dL{fm{Ab$jL@(RF!sGL4=BRF1dXAIEHh%s3LedW&`3cV#EGd#eGaLUw|G>P3R8i#Gl3q4+'
    b'qaso^{Q^}A>&hC&i%e#GG+Ys-Oko{14w2pd>{TX2v_9SMZ#pT%QE6|tKZg-^n?0OEOE=46_{-Sv;BhiRGa7p~ncl`5@uGGzN-l(u'
    b'=;|{0lh*v%^U!Qzqn}-0XFYY2Tv-C<x8vD24)ZTKNWT4BAI!p;25WbAIblT{a_MQ($=bh)CS7}CnBBLjMA&g2M&#@maD23N+AtK{'
    b'u6sL~y$XZEIl1jeMmo93X0txYimU5cCC#$ilzE<K+uJ{7<CIqM3{rr<a`(c;gd7Dz$_#k|so;0R=c*G+I?)VrV;@ukcR=dXII6Xb'
    b'vo&7ttGRtr?bq=_67h1g+wJ!I+du22EHwZC000000001R+n?SKq2zge!*Krh{=d63B28WQr>i_K>Y9|y(bsj6=d68p=8~U7myo(;'
    b'ZlqNH+Ks=Y^1J5FQ2ARoesbDG;l_WU@<(SEdPc>g=*VuOb{|0*0l;e`O+&KZV|ABRF#60lo<O1xB_NZCi0E;U3AyO7y<S5K$Xw6j'
    b'I?~GuAm*Ql(#r`*T$7!N#)Q_`y@;3$g@8q6dVQ1CBk%#Kh)HgEe?x?@6B(Ua0iDbUjn>ENIe)1-uB9zb-}-0Z2S5115B~4T-+3L6'
    b'v7==A!MOO9&g7M_WD#&`+fz7t0000000000008){5trkWa7|t2E6H7U+$-z-WK#a~Qd?3;<|_=@QX&$JXQ;N}+UNZ=wRbmIj<Ge~'
    b'alH7{dR0Z@VY%EK&)m9B>`&T^Mbyl{PV(IT&FR^76m5xrvZI~qR??H=$3twdpwn~mC^G&BB&>0lb3b4luBKGEKQk-hH|827&!dPJ'
    b'?l0I8@H3}@9P%`_mRoryecSVOOUxKS4W$f>u7Otc!A32JHtDjQGc*~4)Ozp8{6Xdlm{OH!&aW6Z=5N@8lQ=}laiyb*{<sk1U!?nK'
    b'ro*|~rwc)T_WK;BRVwTHAo)JZ)SW_%-*r5+#Oxc#@l38W=Qtn9b@<e&LH2SGIkl(U^x>mw0$nv<88@hKR*dJHK1d~2I`ZP^miJiD'
    b'&4(jbSxw%GFxk({#-9wlhVd+?Qc1zMXvuyro?!%0%6GWr6&IXiKU@ADBj(J<U;7MRN!8KRZ|tKe+3mP{$Z^$>CX;lRypOx-mbWRk'
    b'!nyP2TZAs9_a`OhLp;5=fT)r=??u|+Dw;^b4R91V?`4tDg=?Q*-LO`Q5X}RMf9y`xcswBw2mk;8000000002UNXou16aMdrSQ(s@'
    b'EC2e#9|1{K2-5UB=Ibk8awSkeIXCz~bB2FZhtd$!DjhN_=BN$%E46EG%Lt8uqY>aY++||?-HY(YhC%?bK#_pdPzWFuC=w8we`Tn0'
    b'z7nW_o*RM~IV-^Nd-9hCUvnwohpr6?bhUeO9r)Sm?Ku`A5hpQSHf6ks3jE*)|10sgoZmq|e-Hl9>pSc#Gctn>n+e#r-`)NXy+8Wy'
    b'`^O=7uIByjRr~{?{TreEGok%UAGwRFyhYRRUd6w+SR|*eJ0<+z0RR9100000@V7@=)Oo;rV)6jhC=@=CED-<W3J3qQKj!WFZPOfw'
    b'YW_#m>5!*sD%#n~^QxC}n@D%?lZ=B<b7lHMHZmV^GF*lr(HF7lKv^m|2i%Sh+Z`IlBWs1ffR95`)vl_lR$jni))qgecXbs~leivD'
    b'i?g5rWwnTPCni8$jbeOdS|P%JndzpZkbqd{R+bW=bz2JwXtjP*83DDPLPS7rNSlxlkecEuM}g~oTGQeBqkq`(V0^<PqqdP{2B=d<'
    b'kKV^;OY<up=fwb`+ZXq_Ll0{P$^BGwH%yPH;a*l$SOi4N<zi0HsBSPew5-GYLC+bmDR~|Z^sGq6fhb@^&pR(o(*z@W?tG>Q@Svv%'
    b'@S?X17}Gl`BeQ_0@wSUh0-{F1vO8+4`b3S0>3GzX35yyb<M*gc6Hw9n3P^4AegZl>y_bL$f!^`Px^;CP#bHhK0=^3~J+Ba@1HGs9'
    b'Zl(9T(~m&!Q&5&d?~%_zqIb9JX!OqcG*tR)VEQ^Ny`$ZGAm8NeHa^MpZuu_5Eu59qE$UMYCEJeX*LT!!`JjG{0-V!z_QQpn#~|uI'
    b'S^tQi&6Y4%(jLRoYXr#AD+Nf>|LX5gypp+-zt%e$P32>}2!MEBy%kYi2aGuZ006uw{vW_n9x4'
)
