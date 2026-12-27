"""CryptoFiner artwork. Rebuild with tools/build_icons.py."""
import base64
import zlib

NAMES = """
arrow_down check box_filled box_empty custom_equalizer contrast
stacks add upload bucket arrow_left_right dragable
more close subtract radio_filled radio_empty box_intermediate
checkbox-blank-circle-fill info error render download update
pause dropper eye eye_closed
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
    b'c-rk<>$$Q@548kJpaeRQ4qiHt4zvU4Kst~Pqyy*xI=~K~13%ptxy>b+%iiwut@YzP=XL7}3^O5<WRl$u000000001hzlbo+%Q8<x'
    b'KkRXH|3VYHXAfTN9})t`^wI6Uz%6o1Ki*duBd_#M1&HV!3J}vf6ELU09FG^r0%r8X$GndRmjdSWUu=;>0RnoL0)+JL1W4#z36Rpe'
    b'5ul)VAwWrQFF-?YD?m$cCxAe2BY;G2E`UgHDj=lNF9nd_$t9V7A)uu4k97LEfE$&6V9?J5^i=+eLq7?q$j^7+(0>aU=yqdx9fm8z'
    b'%;bI_00000000000000000000egI+K-0od-3cRofQ@Et?AR!+8r9C{5u7dihUwX#^B0*Y$Ljj>M^C5P|-`%|?ZWJ%dKHeRsK;6yF'
    b'G>u<`?UOKUU;pl$tgBbb&sStCX!)T=1*#X@_jm_`!%399xK7h_9X2wJN9Q#)uR@`=&-gVu!-D8ErFc0Son-lkDgCE#vT!f!acf;X'
    b'<5#j<zZvFmuwTa~m9B}cpYb$0!ZFTY0xIXD^MUJ2K<<2WR?j$bK03>FZ19Ymh1S$9kB<9{bCQZFOrLQ`e0H@!{Za5Trdo~u>&@QB'
    b'WCc8X#-RbferBge&$uLw&gvO6UY8Lg_ryq*h7S!-%q0ojy)Jd;<LGB^kh(RAwzxPoiIl1|^&-H<>yl`t-uygcS0)kR85h2vapGs0'
    b'nW<6}Ytqjum|m)*Cl|%HNi=xk|9)M18lTsDBk;w)3$OR#67B#1000000001hcSL;3tEOqh=f@v^sPZ&6-qM~Vyc;>G!LBqc$2%Eg'
    b'&i2wX*gqt&yy#JPXQQL<t<&*tfRXB4O7Dh9{nFC}SkP1aZ_#MOulK)ocPr@J-1*%S>U9u|w*2ZqKykN5?)CE3H*mT;fMO9eF8CWc'
    b'|J@1XZ!7t4`fR`7pL-I2%pU&X`1OtBVDkWEi)$9miw27sT50J?0xIV8St>=nfQHAv)+ky5JpRj8g%5`OqA!b*2x7wppnkR~`5njL'
    b'PiB+1qza((Pg6Nr20u<t_^+$i@=U<R0soXf6Lg!Ud9mi7J=;p4TdubJsc5vP4`*RVBmP1>-($T1691H8vCIOUg{gzyoPQQ6>!j(Q'
    b'5=}wjpJqy_un@!oDExt9sdgFx6#f^1(8>&ynu5arrFepyP6elC{9l(Svxt<sjx;};hbbS*4K9@`BCg+2X^j?g0dCB<R4Txcc_>vy'
    b'uFTIwqA6VQ&oo6!;cv_Zgy!}YX+IkH;eTn0gu-9lO$97AZk5x`@0f%^dL!BAR;~xa{vvk6AOF_=&inq<_x?I?K(9>EDgF94X4!tm'
    b'mmmJ7e`%icY6NZGZZvotogeT|diSq-_YXe=7(Ii5o;(>D%%Ya=pMM}@-olV^<0F@W!yfL~2#z(4y*?Oc9qx}={eXnGuCLi~k0>4h'
    b'0000003Clf|0l@3=KrK#^M3-r`9Bfzf2e~~KQ<8iy>NB}k3T%N9~SvP!;vuUf_YAXKL2O7rZVEB4l;WFPb$tDpgTpV`9CddMNYL#'
    b'i1|O<gKm@KD<@q(`z&n4%Kypv3NdHo|Ck&Dd>!^y_*c1(9P!QXbpCC#Q;Y#Q|EDo~;WgC!pWKXJ`}4|X_@~>~=KmO)1Ti&!^jG=y'
    b'0S?*(^~ApeKls59e(-}I{6EgGeZRxLqVfB(Z++Y6zV{dLCi&Ct{>b<K?sbPI)xKVP^XB*V*Hb|>bN_&HbDQ4{M`-d~<fKhLv##Of'
    b'(9~qOoJ7fy9H$y1|A*@I4RS{QPcZk^Q5@I7+?7no|5+qdk4>J&v1CC${*dO)|6%@5<URkV=F{`?e-6I$e}c33{GY>*<o{fe{{sL3'
    b'00000{09(K<5-36z9;qt#jd`$#@D8HboD)%D=T*MJ*gulck{iU<}U@ud_^dT-&>=((|ncG?-~AX@+&d>Y}_abPm3C2W5HQugwu>c'
    b'zR5y#$uG(wBo9)c<rn7=Qk{0O?lh^ak`mFcspXd@SaweMbHnqM0vDOcD>XaK-5(!A9vx@r(?gE>5ns=AjP$#((e8NXXbLsIFikGv'
    b'JYqF}B6J3y7*5bq$^Wf1`{l<yeSjL}apXqq%Vva!)ciMb5aRm@+-&(}s)HUM^~<l*>w|iHdivxPPa&)48|w9XA%2iI%KW70b&K^C'
    b'QuMkoOhyWT$rI-nLsV|VMJG|^6;r)F)6cilQ$L?>B>k+?>x<NH!}p6)ug~vWUfW5Pm(9@YvO)sN02pW9iDN+Oq;-~F4_kJOhq>;v'
    b'HN7szGcxshIIqh?XwJgdyA7%A#!vD0Y`xCo=j(MIKVPqxEW4Ah*K-y>U$67{)q1_yS@W~?dddsEv-P@mpR-2GD{R8%4+d7%8a6*u'
    b'uj}`*+h^QzUV41~#c?a`K`jIRRc#NoUT?{XEz5goiRZLD`+to2ef!7$y8qC(fAxEhHMsiTPy4rb(RCQEk-P5!00000006)nAxiV6'
    b'`S5n!nkG-38nof5+Jpth>J++RPo-s{tJIo2$Zx9D_FHb(Q2V5<)Wa(*wA%ZS$_#a}Aw9X-QeiY{7&VeQ{#4q;!P@h2|3MS(kLT7f'
    b'?_rvh%imxBt>#Ja?`n4TML<7@{Y$~J#%yXxKghjTO9^xV^CM1I<)aJdqeOiM^BCk&_vIs}_|hjjR*j^YL$hNpE83BwnM0GZ&|;a_'
    b'^P#1i=dE?sX?a_-U}4M{okgf`rAKdzp!^gp)Q?aunhv63a77@Ra5`-|g*a#5Oh#S3v=cSC<#qX2(JjgK=9TE@8@Ge6s2N`cn@4b?'
    b'DTZ98=~e=^H>p$;)i#{a&|WRCz(l25DuPigh!xdyLVW)uIDj2$-tXUE4G2@T65XSw8hWApv3T|@V_AzZ@)qCY@f}?p^?HB3NR$$a'
    b'^#Db>*(r#1gz~eBuNmJ`>vsv&Y|_gFM5~!5UBc=E{=rq#5<#0^q^r+xR4-y}eTJKEg@}WD-D;&sRggYZrtX*JpuUGFdgzj0m^kB-'
    b'Uob>1_4hp~19j68tXVzZ-gJJhwd{)DS^bc!;rgQ14_Wo43#s}crCLezZc5W|ce>k;$n`^NLE?g5Kfe+$wYd_ZAhY26rUvHwQHXMz'
    b'cR~2^i9A5z=JF};_mCdVEluo`*FEZUu)p+BzA=m|rhTaV>V;_^zGe_%uNG$4!*);D6YX>T6cP@s?#8G58J1t?M6PR_v$xBv{n0F='
    b'gt}dxZ^#K*C^7pq%Pc9F;>s$RZljqaisr~_S#G15BZ`=#GdB@V<e5V%KC^xVk9DB-&r}BfndP2QQJa0atv7XG$t0|t1{Myu$0#Lh'
    b'|6Wqr`1b^6T34j;r++d|i;k7|Ot)m6)VBG?nM!{)^>34Ip*8hy?<j4$hU3l#fm%YJ*~J&0I7k~s&)$!A@txy!a~H$)=qSGPwH^*x'
    b'U4PikeO+e<BwPUi00000`~igV2SN|j!D3I;6-nTdU6f+vAi3zvvMpt2rb~M(H$18Hm+X?T<f&H<#z{IZF2+eSE|%jY8<+Ok%(%52'
    b'C&{?f*=rP{tTr7d$+-0E&0Kiw4aO-H<{}Ii;dMpg4%Veyg0T32YLhG68q0m-m3~~dTjO4l6tTic8W-(2NdxeM>E?eqPQ8A7dhX_b'
    b'K2D|dO9N+IWaFf8gFX*d+BiiX<3u=SkM}R$zj*)R{fqZ6-oJSNzSH|Rit{}76<UbOucdt}-HTZ1jhm~(HF*Ex{p;@i>tvkB<KpoB'
    b'>u8*!>TZoneiPAncK~_PN_BSv>HGKY2*1Vedwk6L9x-a<MOS-zbuAQ$-AV<;u94WSgn=R3H3x%n;@LIKaq10{Ey&|!Xzvln$u0>+'
    b'GfusOBoyg5nU4!)oLnX62*;^+o1F7CPG2JWi#HQ`pJjWb{r~^~000000N`SO@$9wcZ+~H2i<St(UTe(D_jUuOwT$0|ztjfM>|k08'
    b'`(60QJE_KuF^p=dzYl+8a+1<y`FdKwzWG!0!<0Pr;7LLJb^eABp>V|C{2l%%j?+BPtEQRv9BZ2D@nISpClkbZUM?sV@w%od^PIKh'
    b'VuL{87@KG^4#;CwIgYDIUsTKyqVk)@r`~0Jd_Uh^Y%oFtYX$7H>{8bxF+*KnvTSdvANKo0mSy!q*n_fue0bQq3}*aI{rPk67rftp'
    b'*S`Ae_NQ<A{IBm{rq^2UhySnde|`H0{<{Cfw|~jF*VMcC_t0w!00000000000QfC@#lM>7t9#r>eE<0`yZBeajejK^_S7W)MVAnp'
    b'#Yf0~gT`}w=k7WFWq1UP>{cwz_{nYRg4Tq-rI$nrF6<%d&jFMX0N5a`ZZ~zodpr7(*EfNS%478OiP3BN9<hHB_`wf;@Pq%q!XKnX'
    b'v)R%#O_92>Xyu!|F?DhEqk|oh>1Hx^aQ!NN7f(R38!MemA88if;AR3v_6d!e87ihvovpCcFTGGe>QqOhe(5&?Qs>I^<d=T8yG-<%'
    b'7xkZdO%I#|_@e*p(c33GkJ#^b00000000000DlN!C9Q(&B0d%>(=Y7fW0j*k2pKflBR5<A!BHN>Z;el=yn(^N1iDHk^w;n`*Ob5X'
    b'j3E75uFc8Ay)S!)++2H4PMg{1a-f2WQ{S9V-&tmgsS(MvaO#F$uE$cp^ezNwiruGv>1_oNO7*9H>1_lM8x70_L`meDekLG#F2p8q'
    b'Og{<e80UfmP6vrk0SP0VC)PP?0pBNgPxi)vP(V&U7@V{7CQ}Z7XpoqhGWd;BOH(p`V3xVsQTbE5-VV9z$;0KpdFH?S<qx<S6st^Q'
    b'^7Ze`1i0s43Lx{xW&*VQjX~nUOh8W7ZZSu|K<1B(jM#`?xZ#y|eq)&7jKFX*>8yZFPf57AvIQipjrA<sgeG8SZIC8K#1k;1FSz$h'
    b'5HO=}`Oix$U``+GoC}!I51a)<6ktkE6ktwI5@1755MW2I6_8reYXqcsTl%Gd$UXgnW%)jEL%$S|2#w&u&Y6-5jDw(YM!yu$J@s#J'
    b'8XeNFE$Z81YuUT-G^H*Ml&K&qw%EFI#6`lxY!`QazM$UHyG?=1)?Vg#=N92*?jg@SIE%xtrqsjr;LjBu;t(PL00000006utg4nCE'
    b'{&dh39+O@^cG@>@#c)&4XPrvVhp8IB#oTwD=W6l3Ps@2e?YHxNoX|-wha%6@MY2f9DYIpeG{uTG-}wBzDq%63fAGxD8XtqK(s1zm'
    b'e0Sls_c=ekudjE}59#02&#mY8i|_ZN@AtcJ`{XmuJ@{)jkUj)>tyvfB;f($PLq8}T6;cu7GmJd?x`Xs*Rw=!<q#3=RmNlv0j$ez&'
    b'rhEG3$pYu}t3+0>gX5l`oCs=m-YemhjWrO!$^+$}XW|v`y?N$0u*`eE<HLHsM(4fA^V9Uam*@4h+ZCSqcSq0szV);B_lx)Uqxbi_'
    b'e>49p-E{EisJ%Ss{n>{w^Z@_>000000Qf5ii|&5!ijexbsTZQ4ea^%z3#6lbZhG~rD=m!LHf_g#>7ogBpIcr2>_Q8}zEg_PUyQWu'
    b'b1v=@AKBfJ@60#<s!dm``~2OWukZQkdwnfNx}|*1#`&A(O#7Vw49<^hZO<X~a{vHf|G@r%{R8_4_7ChI003bB!2W^#1N#T|59}WR'
    b'0000000000000000D%80xG^tgEQ}lTV#dO_F)wB;jO&wU`s%qc1#YZ?8x!HiO1LpEZY+!&lj6pzeDiZ-Uffui@8|1#e)?Wt{FoOz'
    b'7RHTvv14J}m=|JU000000000000000000000DK~Cx+d0tEqQ#+q<7F~^P^JtwUYL=?bUw=6qU7ygU+;m^Q%8ir)a?v-Hhv7PjS&v'
    b'Dj*)s&k#2H{y_8k;_T~Rl+e#b-^lHnXU!Y3i{?kUXlBo!pTQ#Xx}HWsXMI93STq6X!uj9A1$}Q;KRa5q|C&#uXwf;%xQWoRO~Uxn'
    b'0?BCE7)>+-r+J#X>&>-_e&?HcDVe)wv-D%0mdj5rmRfq1A5fN#&d!RL!5Xc7W%p=s+?s+ez)|<C#AQo8!ZL8*xvUV;=R0?}Z0Rq%'
    b'olgO7>DQ~)#3EtQyA_c8eZHROr|0z*N!y5yF7$({$?9mY--1r1pF3;)yrREc9M!H6PyCDMjp<IYWzWyf?v{aP`($Zf4U>Jfe4|B9'
    b'CjR_oD7PFrGjq`dtX)j?sI{J@D+@eOTJN?q^TOYMaGq@@`o`JHhW5R`n?`?-URyjk*q`>Q{dI4A{VB<UeN7|&BEEi39L>}YKBv*u'
    b'V1gd%wkEs*le(`D@MZx30000000000000000002+-$4||X`biJ1Fv}G?fI|AhiM!er@rNR*)-#wfU#-HJdauIB;u7Ax`gO%1oBu_'
    b'X8aYEe>CGCsr-W(|L`v3<NNu}1H1ImVXc6DmR;(aBxb1VOP1|T^}~LD%(AS0;1x{npZ|J%c-ZeFXixwE000000000000000d?QNp'
    b'uL#DiY4X&mUot#Z8<+Z6okBP4snp$FrPky@epC5|Z@Jw8$dfkIFrLiW<BsCr?qWmwg6f(#>L49<bl-o+pGuokx$XJ5|DXx?$8&3Y'
    b'Qg?Mm^ZIXne(>Mb<`n0Ge#nHAFvtc|0jZvSD}gRx9zVJ&A6<Agh#$>QL?3luKJrgXcdP;r5%-W{Avx13z1^0z&|-FRjoDe(m@zu^'
    b';u_&VAEDgjSn@RCblNl+soz}c@z)#*h?g%ok(rduv(Hge2u@vIiO0!D+29A|Y*mb9AbSKinqpXAM!r&~V=lXKrJDGDl@H776BQv?'
    b'9qJASLKHg`U%t3P!%FApgcdWeX%L9#)JnkeTZD;M3GY$*qU;Di7S5hTyyDa)J`!yjL?jxXKvlmY5DieIo1KfIM5W4bDCghQp2f~Z'
    b'YIY>2gcQ0Z+z2ipQCmKVVD>dS{+K#E%Ug|g{5Qc0Y1I6UV0B7Wkf;Zi#!BpTzt{a;XL`Onf2*c%IsCnw=iC3*{PexPa?t`G$SGY~'
    b'{g8?#HC?}HYf%dIbEvAH#?#NQv9Nl-49xeVyuw_|eLqUx?*n0UNbh%<eKHWL%Ter;*FCPxRM8Nvb_cK5bY)~8W~*BmG9&x&HG?*L'
    b'weT{NFl@@Ay!M1W(LNX4=D$n*>~mLN{>cYcXP-}V#cY2u==N-$_eZlA3ca}4v>_*yi;UT2n`XNMiYu#Nx{YRzD4HXyWx0)Jn-5|!'
    b'&ACQCk!KELLq4w^RjK_ml~I0gy4Weo{Y#5orKtl;CSl2L<A8gNQnL2%C6!&3wvEp3iZuT8PsVA{*;g73Te^R>4R;1OQ|Zq;GsL7@'
    b'Xifdwg4dSdEqvVBAW%!_Gy4L#hpUYJ>Zop4c)V`zVz?e1#dp5e!y)_1pzrHCJ0Nc!000000KnG1LjI3<lZgBuy(0zrKN|l4@_!a%'
    b'kNh9fvO@mP7XRV=9~G?gf2fb(MpFzqSKnIY|4=5WMg9-(213F#Ft7^D^M8mi&HtgoF#m@?K)n1PI?VEa`1X=?@-=oHU5xU7IOe2D'
    b'{trh7ndJX)V3I!r{t3OC=iC3*{PexPa=VsKX8AvKnC1UC)X(DlAMX2woB!kR{pkDs?%O_*<^NDF-!A{hk$ou7|Do;)E%JXTlLz@f'
    b'$_+X4e^ibr<o~RlugL#F{*PjwBL9Z~<o^Hw00000051#rlvhn7Im7w*LzSn-)^l)bXy$*Dnz++)MwR}Nou-pAdjRm#bb{{A1|!EM'
    b'GHPHjQoXY2-4Ll?dYXXc;MCc1zu$}f1N&#`{#tq*SWiD33DYh(4xAK}*_xv64TJ1XPC-eHTnaO1g?b%K=@l(&MNZBNwdcAZ`$?rf'
    b'wVZVM?EPm%xq*`l|9`5VJcEhC9dzNZDS()oyf04L@MUaq`Lh5_th<87?1iTdFIvV2wLh=i#5XJ54H}vR<oN7g<+qH#2gpzO<NRU#'
    b'K<J!5jPqh?q&H2GZv~n0C(;b}TjGE}p_W%M<X7kCTl0r%i!*$8{#VkDIKJ@y&v%zd@1Rc{t*?D{t{1VSwmxV3(7Aqy9$Sii2>tp0'
    b'$*+CCx3I5%B7d*?E&JT}{vvjhzZd`3{_b^$qsjhs)Q_(3{q>aHW$qtPZf^6t;RsEhi=4E{CnsO69h#aXqm$8*x|vf==VzV0#;H!<'
    b'AivX7u;#_yMvCJ)n7fh*DOii<s$=tPA}m>u@w4@C!}L#j_pf^Q56kM|X)|@`S;tY$r|0EJ9hkSUsh6jncISb^9vUdz196n<gK-km'
    b'{+M0sS|aE1hii5;ZOjV*0000000000008jwQ1$<^hNl0QEwuf=>@Hs4|H}rX{$CbXPwM|=4r2c=<3~&E&*FG=T#XRDKaLsb{lCnV'
    b'0=++x`{6Mzbu@v|AIk0IceDgJ{kh(epVR;A9iOl7`RRLoG5UYKr+y>%|9aE+3%UQ7xq!jr=zQ2Gl>T3?hp2UGB5M18Sx-}S|1TF%'
    b'_5T6@0000000000004MXp#F~psQ;rF8`S@y(WCy)=2B4q=e_IygwhG<p#D!#j0#<BU;n35&T;GdKe2|uw*F6{32NHb|7kQqS=;(Q'
    b'x4XK5kL~$!T~Pej`PDy<bd~Zg>;KHE_Qxi_2frP^_W9b@m(V7Kyg7e=*Yseq<k#spTYjB>w&hQBFDTpkB&{ax!IuBy%<*szeDN#o'
    b'lO5{M{0I1>$Rq!U&p?rxY{?&}?N96aKe=XiU~B)3nyghze(n3wvi^^j-?skGpvl^^t^cEYzP9y$zO%d}TW|aNKOfC(r2WF3)c=v|'
    b'2h{(eIbM{vj`}~^FQfj?FZ+j4|A#cGQU3=3000000N8FJkpCmu!yy0XxAu3)|4{+?KdSE`|Hm@_N8w*}kpH8MzgXx01fKJMto`$v'
    b'0D&(4VwwMAA0PRt_>SZO>EbW8{MPX`U3^d-f3ffXrH;S6e|%O4@O$U?nqQ&L|Fq}V#NTcCb@`v~o?qlUKT4PX`G21O<~u(S`I&E?'
    b'|7n~5^Y;1A8h%~=r)~c)>-=`#`T3gtg)aZoy8o9t|I<PKk23$$N&b)Gd<yb^NS+Jjtt0<O`(@<+{IY)-`9Gvdjr<<~000000001h'
    b'Cz5C08+Cj1%!7*=<Y8%$fJN@f!^(W)_vA6jO=CEXqVaA4t<xy5qSyM>YzBuiMETtss)rm-qtj=Sv^T*`@Ap|x8lkBd#gV%pkA$8T'
    b'7U@^>1T48ypgI|aIBEUoxu*Vw20b<Z=VZp8Th{;4!8U$m&94cM1Znl`zgDGQ@^fZtTb2T0!@tx_Vl89Azt*clEnv>S)vKaAFz3%n'
    b'deWF*^wtrKkTHKs^OhU)S0et(9l!9c*}3BvzX|^ie@p95^tR8}@%-GZ98rg*ZJadJ@yp*YB>iBKpRjGPBuD~Hb^L|=3+oXQMUfj#'
    b'dfD_C1(CAl9f(p`6KxnTP?_<;)FMil!a8jn0=@k?icE;$aDDb~x(dTl@u;^yry2HGJ)A>J56fcuWvKY#WwAh08hg4}-pY=6LBE(K'
    b'H$q4>xh;Out8aT9nk{wotM+x;Qzy}#C1BkhPrq?k-$CK>>OY>rDx9gXc2~^_YvPoPuZxE){Z+7dv{#1N{a8wb9cM8kXUBlUi|(OK'
    b'Q^Bm=+g0sVm=w;{Y(Fy7$z{4)^-)^hP0uPxUb|hD=XrX1{HN-S(kiwf1^8=oFI-5-Q6QwukQa~$b{#&G!CBIYWRfeNLG7Riq&$tI'
    b'KDcqVhKF;#womHwA>6q{xIboDc0ND;bJ)A31^@s6000000018Q)8`?SJZ~PD&i_9D^>jwWvFZLa$@8*lNXZ;y)0BD6+GnRG`8jk6'
    b'v03IuOyzIP_$w;EY3>Y_zc=G2r%jY*`~{UiXiexD6_0`odx-jT0A&OK?~OS2$^MMh-4bu~sck%gMDI&L>LMZ{N8u*qBE#u^_bDJX'
    b'J&S8d?^XaY|HLW1I{}etvNO?`kQ%!;CniJbz@k!JzRK!xa09UulU#BAiU{H0WOhmg3~pv<aJbal{H6MGaBXqg);|M3_`wf;@c&Kz'
    b'!RmO79u?CM#>HnklU2f!M!>c2um0!(00000000000N_83u$rHQ>zXQ0T<)^NQCROMb>%;=q$P#i+=U`r%83N!8LE@N@%cJUZT%QD'
    b'$JjdSI9_<|t*RpNu-_jqEw`={`<9M#5e@U#QJ(AXIc`m7(TVtzjCQJ9NKc9%PqDp{PS44sNclGqvF2UQy@7eSno{MyWmd%R)HO)9'
    b'vxpb&FWC|BmNP&Gc^W58SDwYQ9r?N?WXzzBQU*pgKnZ=aQ469i9$C(rnv6-R?K`smBJ&LxQ<Z4WuNXJy@7R-*I7P{ErHhFEvUA42'
    b'i_gnUhqgY)JBR%2>nWC1Dx0Qoc|F3^ozfY<>3ryk**AvsnOtYia6OXi@QG7{^yMIO>XS0lhp(y$bk%%kbWq{EF}9sPNF`PV^2^aI'
    b'@3Ewt4;QYoT3i)jvA4{@UrfA?@m)@(l9JJAN#7SwF@q@OJ52J5OU|*M6Mv5pa@OPLK7&_Mb++_7{Va;IjJt=NR}JY>m+q3UdAHp1'
    b'cIC-&?!3B-(5<q*rAU2<XS5a&)Namukv6!3A#&jcxHvfPrI9fB8=ud|a1e@cng<mA%dYi&J|PbX00000000000078{s&T9${@;j5'
    b'6i&*-zW(rcKvEQfRQ-*4`NE4#928K_6+Y0M;UATuQpB_>gUpIG8b$s}W18DCL#N>A9Plf8nJEAECj6nI5J2dlNI<M81Q0tY65yLZ'
    b'QB*lk98^Hh6+w)g72x=9@>dF9bLGGf-6#_18uR2j@Uzw1HWuO{PNHfyrEEk6e(;0;o%nms-=LrW2EXt3JM1epQiTnhI<Rm5y8Z8a'
    b'fArV)k5lek!~5I2_y>IZH+=hNeEXNaa~DN<i>kl9i+^voi>||Pjre~9000000002s{~mGK<R1IP<Q}R~2z(-`C;nFp2m7->>h1bt'
    b'(;WI5{#Vqg$m2M6`mlxPRd3ZPa{YieG73k-mC6g*xVed|q8WmVXA!Cnl*KOBfZ5Suy+cEJWUaIp@O?<C&g#1E-3usIWASg<tE+Ui'
    b'h@086XdMa=R*N_c&IE|7QOsMWl}`9?E8TQ)Bp{Tzm0bytx~&}v=%s#BHv$?tg%bg}B5lHjfLIk*xj1O=)2j~GU+lw<h4Kn7jM_$;'
    b'6(CL>y;vWgt<;xzSr-Ec9(O$E22WTrNuH;ghiQ2P9k*FgsSyzD_q#Pcqq@P|(9%xx7d>af#^iN0(X%2M1yR6^o_AiFrU_>B-1STm'
    b'U_nn2U`4MNFsC<CMrr{;XKfd$1O%M}%kCnr>JxNMOvj6)Ojyu4GJY?@GyxI4t$<iZZzo{T(_0Bh2=s;>>kf50i^Hnu9r!NP^t?ip'
    b'2K1KJyO!Rrryqgdrl2f^-XfoaL~m}_(ddoyX{hvf&-9I7dPBRnAb0XMo1bKQvwWAS3uo=Bi~15%$+nC7@(uM{KB-@&0ONF>^VD$j'
    b';zj*OhkxPLZ1K~Q_TrabBETKJP=HJN&*%MvEtv=RZM~z}Qoe*c4+zioM-kP7$CwiU0000000000b1#(UW%K0%x;^`UIZR>;Pr?RN'
    b')hTpBep9##PnH|6u++JeY#M-t6~$p?Dj~?JE-|B&$oNKfx!rFun?Ap@kTb`oSrgQk<9E>d+5c<f<*PVjv~s2nmw%gI2me+@vl%_c'
    b'mh|;O_Ps-EBw#_`Dj(e<Gm9u-PCsai`X2|bfZ3z12}>ued9L%BBRivwXU1_3Ck75R##!%K3#To8SUet0C&)ET$<3ZB1$`kOg_Iaw'
    b'NEA_mP8A}`X{X6wI_;`@?xH)mQo>WOw3A+S9$gs4oZ3Oegwc=HmoK`3m=NGpq`r09AYG|nWQrKBK8W@`f}>~t!DxJ1ZI>Xz_>`WX'
    b'?`wJ8`1A8dSzx_<nQPWpMXDAPEA&IF8hxUEnB})`_1h~Va#rZKt42Q$D*b$Z+(Ua->1S<p)AIeIH{=SoQI_+9r!}v2Z8)<Bt|a?p'
    b'Hc>`xF#0s>iP#bipoP(-wyzeZ7}<bZD4Rz5oYRHUZW#vXQk#usvbArMa@j4i<rvW0gD_3;>VFi+r($Ejv#P{I<DCu0u`UyOh5$2q'
    b'vH(+hqJSCw5QP^V=Ovu=sUipn$7QR$WuN7BufF3`m(B%fCuz0q#1|f~f`ehh_4uu*BSt#&C~ou@{mZ63X?@B5E&n=@Yb_3nK7w-F'
    b'=Ov&gj*qZSp&|k5TYz?aK6{OeyCA9(tUd)0l7GTyRhe+d<yZZV3j2ai;J3lxvhSLFZB)Mazt%>$^CsZhqwg93000000PvqdSlw=('
    b'YTr!0iP4(?-}{TvUEgc$Pk)O)tj1B2Qlj>6$bTo8<9z=NacxuzPoT=bG!oawsBkqZ{9~g&__**ftOP`9UNloh?54=mNJOs+J}$;*'
    b'5)dS%<Y-@4e7WssE?MpPgbQzMkT#mbf@!eu`06Ln+#6dGT+#C{4I~HjVCvr<hz|6@E4`_Jff2wk;b)Zh*i6WwK4<&={$n}@kN?Te'
    b'_2wSU@|T`bzoYQdqT|&_z>>aIo$U$?GO!l(b*%e(Tr&k!+%t8_z&ZOn3+7&k4=lLSL&me2d8EJdj^tU|nH^_LiKo+3)6<f~AKr{B'
    b')fJQo((5W}zTHt1ZlJR$;t=YeKx9?Nuh3pxZdJk|&>nzq>`G8*6O1g+fG0ZplxoB1Y$wePmZto=-`mDlw7-uo!(ej~Ieh*e9Wej^'
    b'00000000000Qgz_4~wJ&wE'
)
